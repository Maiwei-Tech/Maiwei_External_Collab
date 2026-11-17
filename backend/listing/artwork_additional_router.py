"""Independent additional artwork: exact SKU scope, separate delivery and credit."""
from contextlib import contextmanager
import hashlib
import logging
from io import BytesIO
from types import SimpleNamespace
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from PIL import Image, UnidentifiedImageError
from sqlalchemy import String, case, cast, func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.developer_grant import product_developer_scope_names
from listing.services.product_sku_scope import can_use_granted_product
from auth.models import User
from auth.utils import is_admin
from database import get_db
from listing import additional_artwork_schemas as schema, queries as q
from listing.additional_artwork_models import ArtworkAdditionalRequest as Request
from listing.additional_artwork_models import ArtworkAdditionalDelivery as Delivery
from listing.db import get_db_engine
from listing.services import artwork_additional as service, artwork_manager_access
from listing.services.artwork_dispatch import assignment_roster
from listing.services.artwork_assign import ArtworkAssignError
from listing.services.legacy_product_scope import legacy_product_prefixes_for_user, matches_legacy_product_prefix
from portal.menu_access import require_any_menu, require_menu

router = APIRouter(prefix="/api/listing/artwork-additional", tags=["追加作图需求"])
menu = require_any_menu("listing", "listing_artwork")
operations_menu = require_menu("listing")
logger = logging.getLogger(__name__)


def _legacy():
    
    from listing import router as legacy
    return legacy


def request_db(db: Session = Depends(get_db)):
    try:
        yield db
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "追加作图服务暂不可用，请确认数据库迁移已完成后重试") from None


@contextmanager
def _domain(db):
    try:
        yield
    except (PermissionError, LookupError, ValueError) as exc:
        db.rollback()
        code = (403 if isinstance(exc, PermissionError) else 404 if isinstance(exc, LookupError)
                else 409 if isinstance(exc, service.ConflictError) else 422)
        raise HTTPException(code, str(exc)) from exc


def _can_create(user, db):
    if is_admin(user):
        return True
    from portal.router import get_user_visible_menu_keys
    return "listing" in get_user_visible_menu_keys(user, db)


def _is_manager(user):
    return _legacy()._has_artwork_manager_scope(user)


def _designers(db):
    try:
        roster = assignment_roster(db)
    except ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    names = {entry["name"] for entry in roster}
    users = db.query(User).filter(User.is_active.is_(True), User.full_name.in_(names)).all()
    
    result = []
    for entry in roster:
        matches = [user for user in users if user.full_name == entry["name"]]
        if len(matches) == 1 and sum(item["name"] == entry["name"] for item in roster) == 1:
            result.append({"id": matches[0].id, "name": entry["name"], "businessLine": entry["businessLine"]})
    return result


def _can_upload(row, user, db, roster=None):
    return row.designer_uid == user.id and any(
        item["id"] == user.id and item["businessLine"] == row.business_line
        for item in (_designers(db) if roster is None else roster))


def _visible_filter(user, db, scope):
    if scope == "operations":
        if not _can_create(user, db):
            raise HTTPException(403, "无运营工作台权限")
        
        return Request.creator_uid == user.id
    if _is_manager(user) or artwork_manager_access.is_reviewer(db, user.id):
        return True
    allowed_lines = [entry["businessLine"] for entry in _designers(db) if entry["id"] == user.id]
    return (Request.designer_uid == user.id) & Request.business_line.in_(allowed_lines)


def _assert_visible(row, user, db):
    if _is_manager(user) or artwork_manager_access.is_reviewer(db, user.id):
        return
    if _can_create(user, db) and (row.creator_uid == user.id or _legacy()._has_full_product_scope(user)):
        return
    if _can_upload(row, user, db):
        return
    raise HTTPException(403, "无权查看此追加作图需求")


def _present(row, user, db, rights=None):
    item = service.serialize(db, row)
    manager, reviewer, roster = rights or (
        _is_manager(user), artwork_manager_access.is_reviewer(db, user.id), None)
    item.update(
        canEditOriginalDesigner=row.creator_uid == user.id and _can_create(user, db)
                                and row.status in service.ORIGINAL_DESIGNER_EDITABLE,
        canAssign=manager and row.status in {"pending", "assigned", "rejected"},
        canUpload=row.status in {"assigned", "rejected", "uploading"} and _can_upload(row, user, db, roster),
        canReviewImages=row.status == "review" and not item["operationsReview"]
                        and row.creator_uid == user.id and _can_create(user, db),
        canReview=row.status == "review" and bool(item["operationsReview"]) and reviewer,
        canAdjustSets=row.status == "done" and reviewer,
        canReopen=row.status == "done" and reviewer,
        canCancel=(manager or row.creator_uid == user.id) and row.status in {"pending", "assigned", "rejected"}
                  and not any(d["status"] in {"ready", "uploading"} or any(d["imageUrls"])
                              for d in item["deliveries"]),
    )
    return item


def _product_snapshots(skus, user, db):
    if any(not sku.strip() or len(sku.strip()) > 160 for sku in skus):
        raise HTTPException(422, "SKU 不能为空或超过 160 字")
    skus = [sku.strip() for sku in skus]
    if len(set(skus)) != len(skus):
        raise HTTPException(422, "SKU 不能重复")
    full = _legacy()._has_full_product_scope(user)
    names = set(product_developer_scope_names(user, db)) if not full else set()
    prefixes = legacy_product_prefixes_for_user(user, db) if not full else []
    rows = q.fetch_product_details_batch(get_db_engine(), skus)
    result = []
    for sku in skus:
        row = rows.get(sku)
        if row is None:
            raise HTTPException(404, f"商品不存在：{sku}")
        if not full and not (names & q.product_developer_owner_names(row)
                             or matches_legacy_product_prefix(sku, prefixes)
                             or can_use_granted_product(user, sku)):
            raise HTTPException(403, f"无权为 SKU {sku} 提交追加作图需求")
        result.append({"sku": sku, "name": row.get("mysql_product_name") or row.get("fs_product_name") or sku,
                       "imageUrl": row.get("mysql_pic_url") or "",
                       "developer": row.get("master_developer") or row.get("task_developer") or ""})
    return result


@router.get("/context")
def context(user: User = Depends(menu), db: Session = Depends(request_db)):
    manager = _is_manager(user)
    return {"userId": user.id, "canCreate": _can_create(user, db), "canAssign": manager,
            "canReview": artwork_manager_access.is_reviewer(db, user.id),
            "businessLines": ["puhuo", "jingpu"], "designers": _designers(db) if manager else []}


@router.get("")
def list_requests(scope: Literal["operations", "artwork"] = "operations", status: str = "",
                  businessLine: Literal["", "puhuo", "jingpu"] = "", search: str = Query("", max_length=160),
                  designer: str = Query("", max_length=160),
                  view: Literal["", "assigned", "management"] = "",
                  accountingMonth: str = Query("", pattern=r"^$|^\d{4}-(0[1-9]|1[0-2])$"),
                  requestKey: UUID | None = None, page: int = Query(1, ge=1),
                  pageSize: int = Query(20, ge=1, le=50), user: User = Depends(menu),
                  db: Session = Depends(request_db)):
    query = db.query(Request).filter(_visible_filter(user, db, scope))
    if view == "management" and not (_is_manager(user) or artwork_manager_access.is_reviewer(db, user.id)):
        raise HTTPException(403, "无追加需求管理权限")
    if view == "assigned":
        query = query.filter(Request.designer_uid.isnot(None))
        if not designer.strip():
            query = query.filter(Request.designer_uid == user.id)
    if designer.strip():
        query = query.filter(Request.designer_name == designer.strip())
    if businessLine:
        query = query.filter(Request.business_line == businessLine)
    
    sets = case((Request.status == "cancelled", 0),
                (Request.status == "done", Request.final_sets), else_=Request.required_sets)
    count, known_sets, unknown = query.with_entities(
        func.count(Request.id), func.sum(sets),
        func.sum(case((sets.is_(None), 1), else_=0))).one()
    summary = {"total": count, "sets": float(known_sets or 0), "unestimated": int(unknown or 0)}
    from listing.services.artwork_dashboard import _artwork_month_range
    try:
        start, end, month = _artwork_month_range(accountingMonth)
    except ValueError:
        raise HTTPException(422, "对账月份无效") from None
    
    monthly = query.join(Delivery, (Delivery.id == Request.current_delivery_id)
                         & (Delivery.request_id == Request.id)).filter(
        Delivery.status == "ready", Delivery.completed_at >= start, Delivery.completed_at < end)
    approved = (Request.status == "done") & Request.approved_at.isnot(None) & (Request.final_sets >= 0)
    approved_count, actual, performance, review_count = monthly.with_entities(
        func.sum(case((approved, 1), else_=0)),
        func.sum(case((approved, Request.final_sets), else_=0)),
        func.sum(case((approved, Request.final_sets * Request.factor), else_=0)),
        func.sum(case((Request.status == "review", 1), else_=0))).one()
    accounting = {"month": month, "approvedCount": int(approved_count or 0),
                  "actualSets": float(actual or 0), "performanceSets": float(performance or 0),
                  "pendingReviewCount": int(review_count or 0)}
    
    if any(service.final_sets_unit(SimpleNamespace(audit=audit)) == "performance"
           for (audit,) in monthly.filter(approved).with_entities(Request.audit).all()):
        accounting["actualSets"] = None
    if status:
        query = query.filter(Request.status == status)
    if requestKey:
        query = query.filter(Request.request_key == str(requestKey))
    if search.strip():
        term = search.strip()
        query = query.filter(or_(cast(Request.member_skus, String).contains(term, autoescape=True),
                                 Request.creator_name.contains(term, autoescape=True),
                                 Request.designer_name.contains(term, autoescape=True)))
    total = query.count()
    rows = query.order_by(Request.id.desc()).offset((page - 1) * pageSize).limit(pageSize).all()
    rights = (_is_manager(user), artwork_manager_access.is_reviewer(db, user.id),
              _designers(db) if any(row.designer_uid == user.id for row in rows) else [])
    payload = {"items": [_present(row, user, db, rights) for row in rows], "total": total,
               "summary": summary, "accounting": accounting}
    from listing.services.local_image_display import register_page
    register_page(get_db_engine(), payload)
    return payload


@router.post("")
def create(body: schema.Create, user: User = Depends(operations_menu), db: Session = Depends(request_db)):
    products = _product_snapshots(body.skus, user, db)
    with _domain(db):
        row = service.create_request(db, actor=user, request_key=str(body.requestKey),
            member_skus=[product["sku"] for product in products], products=products,
            business_line=body.businessLine, deliverable_type=body.deliverableType,
            note=body.note, image_language=body.imageLanguage, original_designer_name=body.originalDesignerName)
        db.commit()
        return _present(row, user, db)


@router.get("/{request_id}")
def detail(request_id: int, user: User = Depends(menu), db: Session = Depends(request_db)):
    with _domain(db):
        row = service.get(db, request_id)
        _assert_visible(row, user, db)
        payload = _present(row, user, db)
        from listing.services.local_image_display import register_page
        register_page(get_db_engine(), payload)
        return payload


@router.get("/{request_id}/images.zip")
def download_images(request_id: int, deliveryId: int = Query(..., ge=1),
                    user: User = Depends(menu), db: Session = Depends(request_db)):
    with _domain(db):
        row = service.get(db, request_id)
        _assert_visible(row, user, db)
        if row.current_delivery_id != deliveryId:
            raise HTTPException(409, "交付图片已更新，请刷新需求后重新下载")
        item = service.serialize(db, row)
        if not item["currentImages"]:
            raise HTTPException(404, "暂无可下载的本次交付图片")
    
    db.rollback()
    from listing import router as legacy
    from listing.services.image_proxy import content_disposition_attachment
    from local_image_store import local_product_path, image_info

    def download(url):
        local = local_product_path(url)
        if local is not None:
            return image_info(local)[1], local.read_bytes()
        return legacy._load_listing_image_for_zip(url)

    sku = legacy._safe_zip_component(item["memberSkus"][0], "artwork-additional")[:50]
    name = f"{sku}-追加作图-{request_id}"
    try:
        content = legacy._build_image_zip_package(
            item["currentImages"], sku=name, downloader=download)
    except ValueError as exc:
        raise HTTPException(502, str(exc)) from exc
    return Response(content=content, media_type="application/zip", headers={
        "Content-Disposition": content_disposition_attachment(f"{name}.zip"),
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


@router.post("/{request_id}/assign")
def assign(request_id: int, body: schema.Assign, user: User = Depends(menu), db: Session = Depends(request_db)):
    with _domain(db):
        if not _is_manager(user):
            raise HTTPException(403, "只有美工主管可以预估和分配追加需求")
        row = service.get(db, request_id)
        target = next((item for item in _designers(db) if item["id"] == body.designerUid), None)
        if target is None or target["businessLine"] != row.business_line:
            raise HTTPException(422, "请选择本次需求业务线的在职美工")
        row = service.assign_request(db, actor=user, is_manager=True, request_id=request_id,
            expected_version=body.expectedVersion, designer_uid=target["id"],
            designer_name=target["name"], required_sets=body.requiredSets)
        db.commit()
        return _present(row, user, db)


@router.post("/{request_id}/review")
def review(request_id: int, body: schema.Review, user: User = Depends(menu), db: Session = Depends(request_db)):
    with _domain(db):
        row = service.review_request(db, actor=user, is_manager=artwork_manager_access.is_reviewer(db, user.id),
            request_id=request_id, expected_version=body.expectedVersion, approved=body.decision == "approve",
            final_sets=body.finalSets, sets_unit=body.setsUnit, reason=body.reason)
        db.commit()
        from listing.services.artwork_dashboard import clear_artwork_caches
        clear_artwork_caches()
        return _present(row, user, db)


@router.post("/{request_id}/original-designer")
def set_original_designer(request_id: int, body: schema.OriginalDesigner,
                          user: User = Depends(operations_menu), db: Session = Depends(request_db)):
    if not _can_create(user, db):
        raise HTTPException(403, "需要运营工作台权限")
    with _domain(db):
        row = service.set_original_designer(db, actor=user, request_id=request_id,
            expected_version=body.expectedVersion, original_designer_name=body.originalDesignerName)
        db.commit()
        return _present(row, user, db)


@router.post("/{request_id}/image-review")
def review_images(request_id: int, body: schema.ImageReview, user: User = Depends(operations_menu),
                  db: Session = Depends(request_db)):
    if not _can_create(user, db):
        raise HTTPException(403, "需要运营工作台权限")
    with _domain(db):
        row = service.review_images(db, actor=user, request_id=request_id,
            expected_version=body.expectedVersion, approved=body.decision == "approve", reason=body.reason)
        db.commit()
        return _present(row, user, db)


@router.post("/{request_id}/adjust-sets")
def adjust_sets(request_id: int, body: schema.AdjustSets, user: User = Depends(menu),
                db: Session = Depends(request_db)):
    with _domain(db):
        row = service.adjust_sets(db, actor=user,
            is_manager=artwork_manager_access.is_reviewer(db, user.id),
            request_id=request_id, expected_version=body.expectedVersion,
            final_sets=body.finalSets, sets_unit=body.setsUnit, reason=body.reason)
        db.commit()
        from listing.services.artwork_dashboard import clear_artwork_caches
        clear_artwork_caches()
        return _present(row, user, db)


@router.post("/{request_id}/reopen")
def reopen(request_id: int, body: schema.Reopen, user: User = Depends(menu), db: Session = Depends(request_db)):
    with _domain(db):
        row = service.reopen_request(db, actor=user, is_manager=artwork_manager_access.is_reviewer(db, user.id),
            request_id=request_id, expected_version=body.expectedVersion, reason=body.reason)
        db.commit()
        from listing.services.artwork_dashboard import clear_artwork_caches
        clear_artwork_caches()
        return _present(row, user, db)


@router.post("/{request_id}/cancel")
def cancel(request_id: int, body: schema.Cancel, user: User = Depends(menu), db: Session = Depends(request_db)):
    with _domain(db):
        row = service.get(db, request_id)
        _assert_visible(row, user, db)
        row = service.cancel_request(db, actor=user, is_manager=_is_manager(user), request_id=request_id,
                                     expected_version=body.expectedVersion, reason=body.reason)
        db.commit()
        return _present(row, user, db)


def _read_images(files):
    if not 1 <= len(files) <= 30:
        raise HTTPException(422, "每次请上传 1 至 30 张图片")
    items, total = [], 0
    for file in files:
        buf = file.file.read(10 * 1024 * 1024 + 1)
        total += len(buf)
        if not buf or len(buf) > 10 * 1024 * 1024 or total > 100 * 1024 * 1024:
            raise HTTPException(422, "单张图片最多 10MB，本次合计最多 100MB")
        try:
            with Image.open(BytesIO(buf)) as image:
                fmt = image.format
                if fmt not in {"JPEG", "PNG", "WEBP"} or image.width * image.height > 40_000_000:
                    raise ValueError
                image.verify()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            raise HTTPException(422, "只支持有效的 JPG、PNG、WebP 图片，像素总数不超过 4000 万") from None
        digest = hashlib.sha256(buf).hexdigest()
        items.append((digest, f"{digest[:20]}.{fmt.lower()}", Image.MIME[fmt], buf))
    return items


def _refresh_upload_actor(db, request_id, uid):
    current = db.query(User).filter(User.id == uid).populate_existing().one_or_none()
    if current is None or not current.is_active:
        raise HTTPException(403, "账号权限已变化，上传已停止")
    menu(current_user=current, db=db)
    if not _can_upload(service.get(db, request_id), current, db):
        raise HTTPException(403, "分配或业务线权限已变化，上传已停止")
    return SimpleNamespace(id=current.id, full_name=current.full_name,
                           username=current.username, is_active=True)


def _enqueue_delivery_mirrors(urls):
    """Run only after the complete delivery commits; mirrors never gate delivery."""
    from local_image_store import local_product_path, image_info
    for url in urls:
        try:
            local = local_product_path(url)
            if local is None:
                continue
            from listing.services.artwork_image_mirror import enqueue
            if not enqueue(url, local, image_info(local)[1]):
                logger.warning("artwork_additional.mirror_not_queued")
        except Exception:
            logger.warning("artwork_additional.mirror_queue_failed", exc_info=True)


@router.post("/{request_id}/upload")
def upload(request_id: int, expectedVersion: int = Form(..., ge=1), uploadKey: UUID = Form(...),
           files: list[UploadFile] = File(...), user: User = Depends(menu), db: Session = Depends(request_db)):
    from local_image_store import save_public_image, absolute_public_url, local_product_path
    with _domain(db):
        row = service.get(db, request_id)
        if not _can_upload(row, user, db):
            raise HTTPException(403, "仅本次需求所属业务线的已分配美工可以上传")
        images = _read_images(files)
        actor = SimpleNamespace(id=user.id, full_name=user.full_name, username=user.username, is_active=user.is_active)
        delivery = service.prepare_upload(db, actor=actor, request_id=request_id, expected_version=expectedVersion,
            upload_key=str(uploadKey), fingerprints=[image[0] for image in images])
        ready = delivery.status == "ready"
        urls, lease = list(delivery.image_urls or []), delivery.lease_token
        delivery_id = delivery.id
        db.commit()  
        mirror_urls = urls
        if not ready:
            try:
                for index, (_, _, _, buf) in enumerate(images):
                    if index < len(urls) and urls[index]:
                        continue
                    actor = _refresh_upload_actor(db, request_id, actor.id)
                    db.commit()
                    saved = save_public_image(buf, max_bytes=10 * 1024 * 1024)
                    url = absolute_public_url(saved["url"])
                    service.append_upload(db, actor=actor, request_id=request_id, upload_key=str(uploadKey),
                                          index=index, url=url, lease_token=lease)
                    db.commit()
                actor = _refresh_upload_actor(db, request_id, actor.id)
                finished = service.finish_upload(db, actor=actor, request_id=request_id, upload_key=str(uploadKey), lease_token=lease)
                mirror_urls, delivery_id = list(finished.image_urls or []), finished.id
                db.commit()
            except (service.ConflictError, PermissionError):
                raise
            except HTTPException:
                db.rollback()
                
                service.fail_upload(db, actor=actor, request_id=request_id, upload_key=str(uploadKey),
                                    error="权限已变化，上传停止，请联系主管核查", lease_token=lease)
                db.commit()
                raise
            except Exception:
                db.rollback()
                service.fail_upload(db, actor=actor, request_id=request_id, upload_key=str(uploadKey),
                                    error="本地原图保存中断，请使用原文件重试；已保存图片保留", lease_token=lease)
                db.commit()
                raise HTTPException(503, "本地保存中断，已保留成功图片。请刷新查看交付记录，再使用原文件重试") from None
            _enqueue_delivery_mirrors(mirror_urls)
            
            
            from listing.services.artwork_additional_notice import notify_after_upload
            notify_after_upload(db, request_id=request_id, delivery_id=delivery_id)
        else:
            
            _enqueue_delivery_mirrors(mirror_urls)
        row = service.get(db, request_id)
        _assert_visible(row, user, db)
        return {**_present(row, user, db),
                "localDelivery": bool(mirror_urls) and all(local_product_path(url) is not None for url in mirror_urls)}
