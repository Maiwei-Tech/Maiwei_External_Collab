"""Successful revised-image deliveries and supervisor-owned extra performance."""
from __future__ import annotations

import json
import logging
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import String, bindparam, cast, or_, text
from sqlalchemy.exc import IntegrityError

from listing.constants import biz_line_of, business_line_filter_sql
from listing.revised_work_models import ArtworkRevisedWork as Revised
from listing.sets_review_models import ArtworkSetsReview as Review, COMPLETED_STATUSES
from listing.services.artwork_manager_access import decision_manager


def _date(value):
    if value is None or value == "":
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is not None:
        value = value.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
    return value


def _iso(value):
    return value.isoformat() if value is not None else None


def revision_metadata(*, submission_key, uploaded_at, sku, designer, designer_uid,
                      group=None, first_completed_at=None, note="", developer=""):
    """Freeze delivery facts independently from inherited first-production dates."""
    members = list(dict.fromkeys((group or {}).get("skus") or [sku]))
    return {"version": 1, "submissionKey": submission_key,
            "uploadedAt": _iso(_date(uploaded_at)), "designer": designer,
            "designerUid": designer_uid, "groupId": (group or {}).get("id"),
            "groupType": (group or {}).get("groupType"), "memberSkus": members,
            "businessLine": biz_line_of(sku),
            "firstCompletedAt": _iso(_date(first_completed_at)), "note": note or "",
            "developer": developer or ""}


def record_delivery(db, review):
    """Called after the image commit, inside the Portal finalization transaction."""
    snapshot = review.workload_snapshot or {}
    metadata = snapshot.get("revision")
    if not metadata:
        return None
    if snapshot.get("deliveryReady") is not True:
        raise ValueError("图片尚未保存，不能登记已改图")
    key = metadata.get("submissionKey")
    if not key or key != review.submission_key:
        raise ValueError("改图交付编号不一致")
    existing = db.query(Revised).filter(Revised.submission_key == key).one_or_none()
    if existing is not None:
        return existing
    uploaded_at = _date(metadata.get("uploadedAt"))
    if uploaded_at is None:
        raise ValueError("改图交付缺少实际上传时间")
    members = list(dict.fromkeys(metadata.get("memberSkus") or [review.sku]))
    if review.sku not in members:
        raise ValueError("改图成员快照不一致")
    row = Revised(
        submission_key=key, review_id=review.id, sku=review.sku, group_id=review.group_id,
        member_skus=members, designer_name=metadata.get("designer") or review.designer_name,
        designer_uid=metadata.get("designerUid"), product_name=review.product_name,
        business_line=metadata["businessLine"], uploaded_at=uploaded_at,
        first_completed_at=_date(metadata.get("firstCompletedAt")),
        workload_snapshot=snapshot, version=1, note=metadata.get("note") or "",
        decision_history=[],
    )
    db.add(row)
    db.flush()
    return row


def _reviews(db, rows):
    if not rows:
        return {}
    keys = [row.submission_key for row in rows]
    reviews = db.query(Review).filter(or_(
        Review.id.in_([row.review_id for row in rows]),
        Review.workload_snapshot["revision"]["submissionKey"].as_string().in_(keys),
    )).order_by(Review.id).all()
    by_id = {row.id: row for row in reviews}
    active = {}
    for row in reviews:
        key = ((row.workload_snapshot or {}).get("revision") or {}).get("submissionKey")
        if key and row.status not in ("superseded", "cancelled", "expired"):
            active[key] = row
    return {row.id: active.get(row.submission_key) or by_id.get(row.review_id) for row in rows}


def _image_urls(value):
    """Only explicit public image URLs; never substitute a current SKU gallery."""
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(url.strip() for url in value
                             if isinstance(url, str) and url.strip().startswith(("https://", "http://"))))


def _image_evidence(metadata, count=None):
    images = _image_urls((metadata or {}).get("imageUrls"))
    try:
        count = int(count) if count is not None and not isinstance(count, bool) else None
    except (TypeError, ValueError, OverflowError):
        count = None
    return {"revisionImages": images, "imageEvidence": "snapshot" if images else "unavailable",
            "revisionImageCount": count if count is not None and count >= 0 else len(images) if images else None}


def _item(row, review):
    legacy = row.submission_key.startswith("legacy:")
    status = review.status if review is not None else "approved" if legacy and row.sets is not None else "unknown"
    snapshot = row.workload_snapshot or {}
    original_note = (snapshot.get("legacyEventDetail") or {}).get("note") if legacy else (
        snapshot.get("revision") or {}).get("note")
    return {"id": row.submission_key if legacy else str(row.id), "sku": row.sku, "memberSkus": row.member_skus,
            "designer": row.designer_name, "productName": row.product_name or row.sku,
            "uploadedAt": _iso(row.uploaded_at), "firstCompletedAt": _iso(row.first_completed_at),
            "sets": float(row.sets) if row.sets is not None else None,
            "performanceSets": float(row.performance_sets) if row.performance_sets is not None else None,
            "status": "confirmed" if row.sets is not None else "pending",
            "reviewStatus": status, "reviewId": review.id if review is not None else row.review_id,
            "version": row.version, "note": original_note or "",
            "quantityNote": row.note if row.sets is not None else "",
            "source": "legacy" if legacy else "delivery",
            "legacyCreditedSets": 0 if legacy else None, "groupId": row.group_id,
            "businessLine": row.business_line,
            "canSetQuantity": legacy or status in COMPLETED_STATUSES,
            "quantityBlockReason": "" if legacy or status in COMPLETED_STATUSES else "请先完成图片上传或整改退回图片",
            "countsInPerformance": row.sets is not None and status in COMPLETED_STATUSES,
            **_image_evidence(snapshot.get("legacyEventDetail") if legacy else snapshot.get("revision"),
                              (snapshot.get("legacyEventDetail") or {}).get("uploadedImages") if legacy
                              else review.image_count if review is not None else None)}


def _rows(db, *, start_dt, next_dt, designer="", business_line="", search=""):
    query = db.query(Revised).filter(Revised.uploaded_at >= start_dt, Revised.uploaded_at < next_dt)
    if designer:
        query = query.filter(Revised.designer_name == designer)
    if business_line:
        query = query.filter(Revised.business_line == business_line)
    if search:
        query = query.filter(or_(Revised.sku.ilike(f"%{search}%"), Revised.product_name.ilike(f"%{search}%"),
                                 cast(Revised.member_skus, String).ilike(f"%{search}%")))
    rows = query.order_by(Revised.uploaded_at.desc(), Revised.id.desc()).all()
    
    return [row for row in rows if not business_line or all(
        biz_line_of(sku) == business_line for sku in row.member_skus)]


def _legacy_items(engine, *, start_dt, next_dt, designer, business_line, search, imported_keys=()):
    if engine is None:
        return []
    clauses = ["event_type='ARTWORK_REVISION'", "occurred_at>=:start", "occurred_at<:next",
               business_line_filter_sql("sku", business_line)]
    params = {"start": start_dt, "next": next_dt}
    if designer:
        clauses.append("actor=:designer")
        params["designer"] = designer
    if search:
        clauses.append("sku LIKE :search")
        params["search"] = f"%{search}%"
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id,sku,actor,event_detail,occurred_at FROM listing_product_events WHERE "
            + " AND ".join(clauses) + " ORDER BY occurred_at DESC,id DESC"), params).mappings().all()
    items = []
    for row in rows:
        if f"legacy:{row['id']}" in imported_keys:
            continue
        detail = row["event_detail"]
        if isinstance(detail, str):
            try:
                detail = json.loads(detail)
            except (TypeError, ValueError):
                detail = {}
        detail = detail if isinstance(detail, dict) else {}
        
        if detail.get("submissionKey"):
            continue
        eligible = _legacy_zero_evidence(row, detail)
        items.append({"id": f"legacy:{row['id']}", "sku": row["sku"], "memberSkus": [row["sku"]],
                      "designer": row["actor"] or detail.get("designer") or "",
                      "productName": row["sku"], "uploadedAt": _iso(_date(row["occurred_at"])),
                      "firstCompletedAt": None, "sets": None, "performanceSets": None,
                      "status": "legacy", "reviewStatus": "unknown", "reviewId": None,
                      "version": 0, "note": detail.get("note") or "", "quantityNote": "", "source": "legacy",
                      "legacyCreditedSets": detail.get("addedSets"), "groupId": None,
                      "businessLine": biz_line_of(row["sku"]), "canSetQuantity": eligible,
                      "quantityBlockReason": "" if eligible else "历史已计套或证据不足，须核对旧绩效",
                      "countsInPerformance": False,
                      **_image_evidence(detail, detail.get("uploadedImages"))})
    return items


def _product_cards(engine, skus):
    """Read current reference material for authorized, paginated representative SKUs."""
    from listing import queries
    from listing.services.artwork_groups import _product_artwork_brief

    cards = {}
    for offset in range(0, len(skus), 80):
        batch = skus[offset:offset + 80]
        details = queries.fetch_product_details_batch(engine, batch)
        with engine.connect() as conn:
            tasks = {row["sku"]: row for row in conn.execute(text(
                "SELECT sku,artwork_note,image_language FROM listing_artwork_tasks WHERE sku IN :skus"
            ).bindparams(bindparam("skus", expanding=True)), {"skus": batch}).mappings().all()}
            
            
            current_images = {}
            for row in conn.execute(text(
                "SELECT sku,image_url FROM listing_product_images WHERE sku IN :skus "
                "AND image_type='artwork' AND COALESCE(status,'success')='success' ORDER BY sort_order,id"
            ).bindparams(bindparam("skus", expanding=True)), {"skus": batch}).mappings():
                current_images.setdefault(row["sku"], []).append(row["image_url"])
        for sku in batch:
            row = details.get(sku)
            if row is None:
                continue
            task = tasks.get(sku) or {}
            product = {key: row.get("fs_" + key) for key in (
                "purchase_url", "supplier_url1", "amazon_ref1", "amazon_ref2", "amazon_ref3",
                "purchase_notes", "competitor_asin")}
            product.update(product_name=row.get("mysql_product_name") or row.get("fs_product_name"),
                           supplier_quote=row.get("mysql_supplier_quote"),
                           supplier_name=row.get("mysql_supplier_name") or row.get("fs_supplier_name"),
                           purchase_remark=row.get("mysql_purchase_remark"),
                           fs_raw_product_name=row.get("mysql_fs_product_name"))
            brief = _product_artwork_brief(product, group_note=task.get("artwork_note"))
            brief.update(sku=sku, productName=product["product_name"],
                         developer=row.get("fs_developer") or row.get("mysql_product_developer"),
                         imageLanguage=task.get("image_language"))
            main = _image_urls([row.get("mysql_pic_url"), row.get("mysql_lingxing_pic")])
            cards[sku] = {"productBrief": brief, "mainImage": main[0] if main else None,
                          "developer": brief["developer"],
                          "currentArtworkImages": _image_urls(current_images.get(sku))}
    return cards


def _enrich_items(engine, items):
    skus = list(dict.fromkeys(item["sku"] for item in items))
    cards = _product_cards(engine, skus) if engine is not None and skus else {}
    for item in items:
        card = cards.get(item["sku"]) or {"productBrief": None, "mainImage": None, "developer": None,
                                        "currentArtworkImages": []}
        item.update(card)
        
        if item["productName"] == item["sku"] and card["productBrief"]:
            item["productName"] = card["productBrief"].get("productName") or item["sku"]


def list_revised(db, *, month, designer="", business_line="", search="", page=1, page_size=30,
                 engine=None):
    try:
        start = datetime.strptime(month, "%Y-%m")
        if start.strftime("%Y-%m") != month:
            raise ValueError
    except ValueError as exc:
        raise ValueError("月份须为 YYYY-MM") from exc
    next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    rows = _rows(db, start_dt=start, next_dt=next_month, designer=designer,
                 business_line=business_line, search=search)
    reviews = _reviews(db, rows)
    items = [_item(row, reviews.get(row.id)) for row in rows]
    items.extend(_legacy_items(engine, start_dt=start, next_dt=next_month, designer=designer,
                               business_line=business_line, search=search,
                               imported_keys={row.submission_key for row in rows}))
    items.sort(key=lambda item: (item["uploadedAt"] or "", str(item["id"])), reverse=True)
    confirmed = [item for item in items if item["countsInPerformance"]]
    summary = {
        "skuCount": len({sku for item in items for sku in (item["memberSkus"] or [item["sku"]])}),
        "revisionCount": len(items),
        "confirmedSets": round(sum(item["sets"] for item in confirmed), 3),
        "performanceSets": round(sum(item["performanceSets"] for item in confirmed), 3),
        "pendingCount": sum(not item["countsInPerformance"] and (
            item["source"] == "delivery" or item["canSetQuantity"]) for item in items),
    }
    total = len(items)
    page_items = items[(page - 1) * page_size:page * page_size]
    _enrich_items(engine, page_items)
    return {"items": page_items, "total": total,
            "totalPages": (total + page_size - 1) // page_size, "page": page, "pageSize": page_size,
            "summary": summary, "month": month, "businessLine": business_line}


def _legacy_zero_evidence(row, detail):
    try:
        return (bool(row["actor"]) and Decimal(str(detail.get("addedSets"))) == 0
                and Decimal(str(detail.get("prevSets"))) > 0
                and int(detail.get("uploadedImages") or 0) > 0 and not detail.get("submissionKey"))
    except (InvalidOperation, ValueError, TypeError):
        return False


def _import_legacy(db, *, record_id, engine, note):
    if not (note or "").strip():
        raise ValueError("核定历史改图必须填写核对说明")
    if engine is None:
        raise ValueError("历史改图来源暂时不可读取")
    with engine.connect() as conn:
        source = conn.execute(text(
            "SELECT id,sku,actor,event_detail,occurred_at FROM listing_product_events "
            "WHERE id=:id AND event_type='ARTWORK_REVISION'"), {"id": int(record_id.split(":")[1])}).mappings().first()
        if source is None:
            raise LookupError("历史改图事件不存在")
        detail = source["event_detail"]
        detail = json.loads(detail) if isinstance(detail, str) else detail
        if not isinstance(detail, dict) or not _legacy_zero_evidence(source, detail):
            raise ValueError("历史改图已有计套或成功证据不足，不能重复增加绩效")
        at = _date(source["occurred_at"])
        start = at.replace(hour=0, minute=0, second=0, microsecond=0)
        credit = conn.execute(text(
            "SELECT id FROM listing_artwork_revision_credits WHERE sku=:sku "
            "AND credited_at>=:start AND credited_at<:end LIMIT 1"),
            {"sku": source["sku"], "start": start, "end": start + timedelta(days=1)}).first()
        if credit is not None:
            raise ValueError("该 SKU 当天存在旧改图计套，请核对原绩效，不能重复补计")
        product = conn.execute(text(
            "SELECT m.product_name,m.developer,m.image_uploaded_at,t.source_json "
            "FROM listing_product_master m LEFT JOIN listing_artwork_tasks t ON t.sku=m.sku "
            "WHERE m.sku=:sku"), {"sku": source["sku"]}).mappings().first()
    if product is None:
        raise ValueError("历史改图商品资料缺失，请先核对")
    from auth.models import User
    people = db.query(User.id, User.full_name).filter(or_(
        User.full_name == source["actor"], User.username == source["actor"])).all()
    if len(people) != 1:
        raise ValueError("历史上传账号无法唯一对应员工，请核对后处理；不能改记给当前美工")
    from listing.services.artwork_workload import workload_from_source
    workload = workload_from_source(product["source_json"]) or {"factor": 1}
    row = Revised(
        submission_key=record_id, review_id=None, sku=source["sku"], member_skus=[source["sku"]],
        designer_name=people[0].full_name, designer_uid=people[0].id,
        product_name=product["product_name"],
        business_line=biz_line_of(source["sku"]), uploaded_at=at,
        first_completed_at=_date(product["image_uploaded_at"]), version=0,
        workload_snapshot={**workload, "revision": {"developer": product["developer"] or ""},
                           "legacyEventId": source["id"], "legacyEventDetail": detail},
        decision_history=[],
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        row = (db.query(Revised).filter(Revised.submission_key == record_id).populate_existing()
               .with_for_update().one())
    return row


def set_quantity(db, *, record_id, sets, expected_version, note, operator_uid, engine=None):
    manager = decision_manager(db, operator_uid)
    if manager is None:
        raise PermissionError("只有通讯录中在职的美工部主管可以核定改图套数")
    try:
        amount = Decimal(str(sets))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("改图套数须为数字") from exc
    if not amount.is_finite() or amount < 0 or amount > 99 or amount % Decimal("0.25"):
        raise ValueError("改图套数须为 0 至 99，且为 0.25 的倍数")
    record_id = str(record_id)
    legacy = record_id.startswith("legacy:")
    if legacy:
        if not (note or "").strip():
            raise ValueError("核定历史改图必须填写核对说明")
        if not record_id[7:].isdigit() or int(record_id[7:]) <= 0:
            raise LookupError("历史改图编号无效")
        predicate = Revised.submission_key == record_id
    else:
        if not record_id.isdigit():
            raise LookupError("改图编号无效")
        predicate = Revised.id == int(record_id)
    row = (db.query(Revised).filter(predicate).populate_existing()
           .with_for_update().one_or_none())
    if row is None and legacy:
        if expected_version != 0:
            raise ValueError("历史改图状态已变化，请刷新后核对")
        row = _import_legacy(db, record_id=record_id, engine=engine, note=note)
    if row is None:
        raise LookupError("改图记录不存在，历史日志不能直接核定")
    review = _reviews(db, [row]).get(row.id)
    if not legacy and (review is None or review.status not in COMPLETED_STATUSES):
        raise ValueError("请先完成图片上传或整改退回图片，再核定改图套数")
    if row.version != expected_version:
        last = (row.decision_history or [])[-1:]
        if (last and last[0].get("expectedVersion") == expected_version
                and last[0].get("operatorUid") == operator_uid
                and row.sets == amount and (row.note or "") == (note or "").strip()):
            return _item(row, review)
        raise ValueError("改图套数已被修改，请刷新后核对")
    factor = Decimal(str((row.workload_snapshot or {}).get("factor", 1)))
    performance = (amount * factor).quantize(Decimal("0.001"))
    now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
    history = list(row.decision_history or [])
    history.append({"expectedVersion": expected_version, "sets": str(amount),
                    "previousSets": str(row.sets) if row.sets is not None else None,
                    "performanceSets": str(performance), "note": (note or "").strip(),
                    "operatorUid": manager.id, "operator": manager.full_name or manager.username,
                    "decidedAt": now.isoformat()})
    row.sets, row.performance_sets = amount, performance
    row.version += 1
    row.note, row.decision_history = (note or "").strip(), history
    db.flush()
    return _item(row, review)


def contribution_cards(*, start_dt, next_dt, designer="", business_line="", strict=False, db=None):
    """Read confirmed extra work only; never creates tables or touches MySQL."""
    try:
        if db is None:
            import database
            context = database.SessionLocal()
        else:
            context = nullcontext(db)
        with context as session:
            rows = _rows(session, start_dt=start_dt, next_dt=next_dt, designer=designer,
                         business_line=business_line)
            reviews = _reviews(session, rows)
            out = {}
            for row in rows:
                review = reviews.get(row.id)
                legacy = row.submission_key.startswith("legacy:")
                if row.sets is None or row.sets <= 0 or (not legacy and (review is None or review.status not in COMPLETED_STATUSES)):
                    continue
                out.setdefault(row.designer_name, []).append({
                    "sku": row.sku, "productName": f"{row.product_name or row.sku}(改图)",
                    "developer": ((row.workload_snapshot or {}).get("revision") or {}).get("developer") or "-",
                    "supplierName": "", "mainImage": None,
                    "completedAt": _iso(row.uploaded_at), "completedSets": float(row.performance_sets),
                    "artworkImageCount": 0, "isComboGroup": False, "isRevisionCredit": True,
                    "isRevisedWork": True, "revisionId": row.id, "creditNote": row.note or "",
                    "businessLine": row.business_line,
                    "memberSkus": row.member_skus, "actualSets": float(row.sets),
                })
            return out
    except Exception:
        if strict:
            raise
        logging.getLogger(__name__).exception("Revised artwork performance unavailable")
        return {}
