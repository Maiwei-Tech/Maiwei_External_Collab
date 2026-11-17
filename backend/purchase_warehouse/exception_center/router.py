"""See the collaboration README for environment and data scope."""
import logging
from datetime import date
from typing import Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user, require_admin
from auth.models import User
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_menu

from . import service
from .models import WarehouseException, WarehouseExceptionResolution
from .schemas import (
    ExceptionCreateRequest,
    ExceptionReviewRequest,
    ResolutionCreateRequest,
    ResolutionUpdateRequest,
    ReturnDoneRequest,
)


from .service import _res_brief

logger = logging.getLogger(__name__)






router = APIRouter(
    prefix="/api/purchase-warehouse/exception-center",
    tags=["云仓异常台"],
)
from .handoff_router import router as handoff_router
router.include_router(handoff_router)
from .resupply_logistics_router import router as resupply_logistics_router
router.include_router(resupply_logistics_router)
from .resupply_lookup_router import router as resupply_lookup_router
router.include_router(resupply_lookup_router)
from .workflow_router import router as workflow_router
router.include_router(workflow_router)


SOURCE_LABELS = {"qc": "质检抽检发现", "assembly": "组装全检发现", "stock_in": "入库复核差异"}


def _scope(db: Session, user: User) -> str:
    """'all' = admin 或有 warehouse_exception(仓库操作台,看全部);'mine' = 其他登录用户。

    查菜单失败 fail-closed → 'mine':宁可让仓库的人少看一眼,不能把全公司的异常单摊给路人。
    """
    from portal.router import get_user_visible_menu_keys

    try:
        if is_admin(user):
            return "all"
        visible = set(get_user_visible_menu_keys(user, db) or [])
        return "all" if "warehouse_exception" in visible else "mine"
    except Exception as exc:                                    # noqa: BLE001
        logger.warning("exception_center.scope_lookup_failed uid=%s: %s",
                       getattr(user, "id", None), exc)
        return "mine"


def _can_decide(exc: WarehouseException, user: User) -> bool:
    """决策动作限「被指派人 or admin」。

    抽成谓词是因为详情端点要把同一个判断**回给前端**(抽屉据此决定显不显示
    「重发卡片」)—— 两处各写一遍口径迟早漂。
    """
    if is_admin(user):
        return True
    return bool(exc.owner_user_id and exc.owner_user_id == user.id)


def _assert_can_decide(exc: WarehouseException, user: User) -> None:
    if not _can_decide(exc, user):
        raise HTTPException(status_code=403, detail="只有该异常的负责人或管理员可以做决策")


def _schedule_feishu(background_tasks: BackgroundTasks, msg) -> None:
    """把飞书推送挂到后台。

    service.notify_exception_owner 只建 Message 行,不推 —— 真正的推送在
    messages/router.py 的 _push_feishu_async 里,而它只被 HTTP 端点 add_task
    触发(没有 job 扫表)。所以这里必须显式挂一次,否则飞书静默收不到。
    该函数自带幂等(查 feishu_pushed_at)与全量 try/except,不会拖垮请求。
    """
    if msg is None:
        return
    from messages.router import _push_feishu_async
    background_tasks.add_task(_push_feishu_async, msg.id)


def _exc_brief(exc: WarehouseException, allocated: int,
               reporter_name: Optional[str] = None) -> dict:
    return {
        "id": exc.id, "sku": exc.sku, "product_name": exc.product_name,
        
        
        
        "reporter_name": reporter_name,
        "order_sn": exc.order_sn, "item_id": exc.item_id,
        "quantity_exception": exc.quantity_exception,
        "handling_quantity": service.handling_quantity(exc),
        "allocated_quantity": allocated,
        "remaining_quantity": service.handling_quantity(exc) - allocated,
        "exception_type": exc.exception_type, "exception_detail": exc.exception_detail,
        "photos": exc.photos_json or [],
        "status": exc.status, "source_type": exc.source_type, "source_ref": exc.source_ref,
        "source_label": SOURCE_LABELS.get(exc.source_type or "", exc.source_type),
        "owner_role": exc.owner_role, "owner_user_id": exc.owner_user_id,
        "owner_name": exc.owner_name,
        "close_reject_reason": exc.close_reject_reason,
        "reported_at": exc.reported_at.isoformat() if exc.reported_at else None,
    }


@router.get("/pending-count")
def pending_count(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """只统计本人现在可处理的异常；管理员和仓库全量查看权限不扩大提醒范围。"""
    from sqlalchemy import and_, func, or_

    E, R = WarehouseException, WarehouseExceptionResolution
    allocated = (db.query(func.coalesce(func.sum(R.quantity), 0))
                 .filter(R.exception_id == E.id).scalar_subquery())
    has_resolutions = db.query(R.id).filter(R.exception_id == E.id).exists()
    unsettled = db.query(R.id).filter(R.exception_id == E.id, R.status != "已了结").exists()
    
    limit = func.coalesce(E.handling_quantity, E.quantity_exception)
    actionable = or_(allocated < limit,
                     and_(allocated == limit, has_resolutions, ~unsettled))
    
    if not service.past_pickup_cutoff():
        needs_code = db.query(R.id).filter(
            R.exception_id == E.id, R.return_decision.is_(True), R.return_done.is_(False),
            R.warehouse_manual_json["return"]["completed"].as_boolean().is_not(True),
            R.return_method == "上门取件", func.trim(func.coalesce(R.pickup_code, "")) == "",
        ).exists()
        actionable = or_(actionable, needs_code)
    from .models import WarehouseResolutionHandoff as H
    warehouse_attention = (db.query(H.resolution_id).join(R, R.id == H.resolution_id).filter(
        H.exception_id == E.id, R.status != "已了结",
        or_(H.reply_status == "blocked", R.warehouse_manual_json["needs_scope_review"].as_boolean().is_(True)),
    ).exists())
    actionable = or_(actionable, warehouse_attention)
    count = db.query(func.count(E.id)).filter(
        E.owner_user_id == user.id,
        or_(E.status == "待决策", and_(E.status == "处理中", actionable)),
    ).scalar()
    return {"count": int(count or 0)}


@router.get("/assignee-options")
def assignee_options(
    q: str = "",
    limit: int = 20,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """按姓名搜负责人候选(新建异常 / 改指派用)。

    项目里没有面向普通用户的选人接口(users 那套是 admin only),这里给一个**最小**的:
    只回 id + 姓名,不暴露任何其它字段。
    门禁:仓库操作台 / admin 放行;决策人改指派也要选人,放行条件是「手上有一张没关的单」——
    不然这是个全员姓名录,不给随便谁翻。
    """
    from auth.models import User as UserModel

    if _scope(db, user) != "all":
        owns = (db.query(WarehouseException.id)
                .filter(WarehouseException.owner_user_id == user.id,
                        WarehouseException.status != "已关闭")
                .first())
        if owns is None:
            raise HTTPException(status_code=403, detail="只有异常单负责人或仓库操作台可以搜人")

    query = db.query(UserModel).filter(UserModel.is_active.is_(True))
    kw = (q or "").strip()
    if kw:
        query = query.filter(UserModel.full_name.ilike(f"%{kw}%"))
    rows = query.order_by(UserModel.full_name).limit(max(1, min(limit, 50))).all()
    return {
        "options": [
            {"user_id": u.id, "name": u.full_name or u.username} for u in rows
        ]
    }


@router.get("/list")
def list_exceptions(
    status: str = "",
    owner_user_id: int = 0,
    sku: str = "",
    order_sn: str = "",
    reporter: str = "",
    pending_return: int = 0,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    scope = _scope(db, user)
    if scope == "mine":
        owner_user_id = user.id
    
    
    q = db.query(WarehouseException)
    if pending_return:
        q = service.narrow_to_pending_return(q)
    if status:
        q = q.filter(WarehouseException.status == status)
    if owner_user_id:
        q = q.filter(WarehouseException.owner_user_id == owner_user_id)
    if sku.strip():
        q = q.filter(WarehouseException.sku == sku.strip())
    if order_sn.strip():
        q = q.filter(WarehouseException.order_sn == order_sn.strip())
    
    
    
    kw = (reporter or "").strip()
    if kw:
        from auth.models import User as PortalUser

        like = f"%{kw}%"
        hit = [int(r[0]) for r in
               db.query(PortalUser.id)
               .filter(PortalUser.full_name.ilike(like)
                       | PortalUser.username.ilike(like)).all()]
        if not hit:
            return {"scope": scope, "records": []}
        q = q.filter(WarehouseException.reported_by.in_(hit))
    rows = q.order_by(WarehouseException.id.desc()).limit(500).all()
    
    
    names = _reporter_names(db, [e.reported_by for e in rows])
    return {"scope": scope,
            "records": [
                _exc_brief(e, service.allocated_quantity(db, e.id),
                           names.get(int(e.reported_by)) if e.reported_by else None)
                for e in rows]}


def _reporter_names(db: Session, ids) -> Dict[int, str]:
    """See the collaboration README for environment and data scope."""
    want = {int(i) for i in (ids or []) if i}
    if not want:
        return {}
    from auth.models import User as PortalUser

    got: Dict[int, str] = {}
    for uid, full, uname in (
        db.query(PortalUser.id, PortalUser.full_name, PortalUser.username)
        .filter(PortalUser.id.in_(want)).all()
    ):
        nm = (full or uname) or None
        if nm:
            got[int(uid)] = nm
    return got


def _reporter_name(db: Session, exc: WarehouseException) -> Optional[str]:
    """单条用(详情 / 票据 / 标签)。批量场景走 `_reporter_names`,理由见那边的红字。"""
    if not exc.reported_by:
        return None
    return _reporter_names(db, [exc.reported_by]).get(int(exc.reported_by))



@router.get("/{exception_id}/label.pdf",
            dependencies=[Depends(require_menu("warehouse_exception"))])
def exception_label_pdf(
    exception_id: int,
    copies: int = 1,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """异常标签 PDF —— 贴在异常货上,让这堆认得出、找得到。

    走 PDF 不走网页打印:纸张尺寸 / 方向 / 边距定死在文件里,不依赖现场的人
    把打印对话框设对。`copies` 在 labels_pdf.build_pdf 里夹到 1..20。
    """
    from fastapi import Response

    from . import labels_pdf

    exc = db.get(WarehouseException, exception_id)
    if exc is None:
        raise HTTPException(status_code=404, detail="异常单不存在")

    kinds, truncated = service.exception_kinds(exc)
    try:
        blob = labels_pdf.build_pdf(
            exc, kinds=kinds, truncated=truncated,
            reporter_name=_reporter_name(db, exc), copies=copies)
    except Exception:                                       # noqa: BLE001
        logger.exception("生成异常标签失败 id=%s", exception_id)
        
        raise HTTPException(status_code=500, detail="标签生成失败，请稍后重试或联系管理员")

    
    
    return Response(
        content=blob,
        media_type="application/pdf",
        headers={"Content-Disposition":
                 'attachment; filename="exception-%s.pdf"' % exception_id},
    )



@router.post("", dependencies=[Depends(require_menu("warehouse_exception"))])
def create_exception(
    req: ExceptionCreateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    try:
        exc, info = service.merge_or_create_exception(db, req, user)
        msg = service.notify_after_merge(
            db, exc, info,
            exception_type=req.exception_type,
            quantity=req.quantity_exception,
            operator_id=user.id,
        )
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    if msg is not None and req.photos:
        from purchase_warehouse.qc.termination import push_notice

        background_tasks.add_task(push_notice, msg.id)
    else:
        _schedule_feishu(background_tasks, msg)
    return {
        "id": exc.id,
        "existing": info["existing"],
        
        "notified": msg is not None,
        "quantity_merged": (not info["existing"]) or info["is_new_kind"],
        "owner_ignored": info["owner_ignored"],
    }


@router.get("/{exception_id}")
def get_exception(
    exception_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    exc = db.get(WarehouseException, exception_id)
    if exc is None:
        raise HTTPException(status_code=404, detail="异常单不存在")
    
    scope = _scope(db, user)
    if scope != "all" and not _can_decide(exc, user):
        raise HTTPException(status_code=403, detail="这张异常单不是指派给你的")
    allocated = service.allocated_quantity(db, exception_id)
    
    
    try:
        roster_empty = not service.list_return_handlers(db)
    except Exception:                                           # noqa: BLE001
        roster_empty = False
    from . import resolution_scope
    return {
        "exception": _exc_brief(exc, allocated),
        "current_user": {"user_id": user.id, "name": user.full_name or user.username},
        "processing_sources": resolution_scope.options(db, exc),
        
        
        "resolutions": [
            dict(_res_brief(r), created_at=r.created_at.isoformat() if r.created_at else None)
            for r in service.list_resolutions(db, exception_id)
        ],
        "allocated_quantity": allocated,
        "remaining_quantity": service.handling_quantity(exc) - allocated,
        "can_decide": _can_decide(exc, user),
        "return_roster_empty": roster_empty,
        "scope": scope,
        "reporter_name": _reporter_name(db, exc),
        "source_label": SOURCE_LABELS.get(exc.source_type or "", exc.source_type),
    }


@router.post("/{exception_id}/resolutions")
def add_resolution(
    exception_id: int,
    req: ResolutionCreateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    exc = db.get(WarehouseException, exception_id)
    if exc is None:
        raise HTTPException(status_code=404, detail="异常单不存在")
    _assert_can_decide(exc, user)
    try:
        res = service.add_resolution(db, exception_id, req, user)
        db.commit()
    except PermissionError as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    try:
        roster_empty = not service.list_return_handlers(db)
    except Exception:
        roster_empty = False        
    
    
    if not getattr(res, "_already_recorded", False) and res.return_decision and (res.return_method == "自寄" or bool(res.pickup_code)):
        from . import return_cards

        background_tasks.add_task(return_cards.push_return_cards_async, res.id)
    from .handoff_router import schedule_ops
    schedule_ops(background_tasks, getattr(res, "_warehouse_notification", None))
    return {"id": res.id,
            "remaining_quantity": service.handling_quantity(exc)
            - service.allocated_quantity(db, exception_id),
            "roster_empty": roster_empty}


@router.put("/resolutions/{resolution_id}")
def update_resolution(
    resolution_id: int,
    req: ResolutionUpdateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    from . import handoffs
    try:
        exc, res, h = handoffs.lock_resolution(db, resolution_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    _assert_can_decide(exc, user)

    old_code = res.pickup_code
    data = req.model_dump(exclude_unset=True)
    data.pop("request_id", None)
    if "source_allocations" in data:
        db.rollback()
        raise HTTPException(409, "意见对应的来货请从原单的范围核对入口更正，原记录保留")
    if "resupply_tracking_no" in data:
        if data["resupply_tracking_no"] != res.resupply_tracking_no:
            db.rollback()
            raise HTTPException(409, "补发物流请在本条意见的补发物流入口补录或更正；原记录保留")
        data.pop("resupply_tracking_no")  
    data.pop("quantity", None)      
    expected_decision_revision = data.pop("expected_decision_revision", None)
    expected_revision = data.pop("expected_revision", None)
    before = handoffs.decision_snapshot(res)
    meaning_changed = any(k in data and str(data[k]) != str(before.get(k)) for k in handoffs.MEANING_FIELDS)
    if meaning_changed and h and (expected_decision_revision, expected_revision) != (h.decision_revision, h.revision):
        db.rollback()
        raise HTTPException(409, "处理意见或现场结果已变化，请先刷新核对本条意见版本")
    if exc.status in ("已关闭", "待关闭复核"):
        db.rollback()
        raise HTTPException(409, "异常已进入结案流程，不能直接更改处理明细")
    
    
    
    
    data.pop("return_done", None)
    if "resupply_done" in data:
        db.rollback()
        raise HTTPException(409, "补发到货不等于质检通过；请走补发质检，或在本条意见人工补记质检通过")
    for field, value in data.items():
        setattr(res, field, value)

    
    
    
    if res.return_decision:
        if res.return_method not in ("自寄", "上门取件"):
            db.rollback()
            raise HTTPException(status_code=400, detail="退货必须选方式：自寄 或 上门取件")
        if res.return_method == "自寄" and not (res.return_ship_to or "").strip():
            db.rollback()
            raise HTTPException(status_code=400, detail="自寄必须填寄件信息（收件人 / 电话 / 地址）")
        
        
        
        if res.return_method == "自寄":
            res.pickup_code = None
            res.pickup_date = None

    
    
    code_changed = (bool(res.return_decision) and res.return_method == "上门取件"
                    and bool(res.pickup_code) and res.pickup_code != old_code)
    if code_changed:
        
        
        
        past = service.past_pickup_cutoff()
        if past and not old_code:
            db.rollback()
            raise HTTPException(
                status_code=400,
                detail="已过 12:00，今天不能再提交退货码；明天上午再填",
            )
        
        
        if not past:
            res.pickup_date = date.today()

    try:
        warehouse_message = handoffs.record_decision(db, exc, res, user, before=before) if meaning_changed else None
    except handoffs.HandoffConflict as e:
        db.rollback()
        raise HTTPException(409, str(e))
    service.sync_resolution_status(res)
    db.commit()
    from .handoff_router import schedule_ops
    schedule_ops(background_tasks, warehouse_message)
    if meaning_changed:
        from .return_cards import refresh_return_cards_async
        background_tasks.add_task(refresh_return_cards_async, res.id)
    if code_changed:
        
        from . import return_cards

        background_tasks.add_task(return_cards.push_return_cards_async, res.id)
    return {"ok": True, "status": res.status,
            "pickup_date": res.pickup_date.isoformat() if res.pickup_date else None,
            "code_changed": code_changed}


@router.put("/{exception_id}/owner")
def change_owner(
    exception_id: int,
    payload: dict,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """改指派 —— 决策人是「运营或采购」不固定,发起后可切。"""
    exc = db.get(WarehouseException, exception_id)
    if exc is None:
        raise HTTPException(status_code=404, detail="异常单不存在")
    _assert_can_decide(exc, user)
    role = (payload or {}).get("owner_role")
    if role not in ("ops", "purchase", "qc"):
        raise HTTPException(
            status_code=400, detail="owner_role 只能是 ops / purchase / qc"
        )
    exc.owner_role = role
    exc.owner_user_id = (payload or {}).get("owner_user_id")
    exc.owner_name = (payload or {}).get("owner_name")
    msg = service.notify_exception_owner(db, exc, operator_id=user.id)
    db.commit()
    _schedule_feishu(background_tasks, msg)
    return {"ok": True, "owner_role": exc.owner_role, "owner_name": exc.owner_name}


@router.post("/{exception_id}/request-close")
def request_close(
    exception_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    exc = db.get(WarehouseException, exception_id)
    if exc is None:
        raise HTTPException(status_code=404, detail="异常单不存在")
    _assert_can_decide(exc, user)
    try:
        exc = service.request_close(db, exception_id)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    
    
    msg = None
    try:
        with db.begin_nested():
            msg = service.notify_close_request(db, exc, user)
        db.commit()
    except Exception as e:                                      # noqa: BLE001
        logger.warning("request_close.notify_failed id=%s: %s", exception_id, e)
    _schedule_feishu(background_tasks, msg)
    return {"ok": True, "status": exc.status}


@router.post("/{exception_id}/review")
def review(
    exception_id: int,
    req: ExceptionReviewRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _user: User = Depends(require_admin),
):
    """关闭复核 —— **仅管理员**。"""
    try:
        exc = service.review_close(db, exception_id, req.action, req.reason)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    
    msg = None
    try:
        with db.begin_nested():
            msg = service.notify_review_result(db, exc, req.action, req.reason)
        db.commit()
    except Exception as e:                                      # noqa: BLE001
        logger.warning("review.notify_failed id=%s: %s", exception_id, e)
    _schedule_feishu(background_tasks, msg)
    return {"ok": True, "status": exc.status}










@router.get("/resolutions/{resolution_id}/return-task")
def return_task(
    resolution_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    try:
        return service.return_task_view(db, resolution_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/resolutions/{resolution_id}/return-done")
def return_done(
    resolution_id: int,
    req: ReturnDoneRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    try:
        result = service.complete_return(
            db, resolution_id, tracking_no=req.tracking_no, receipts=req.receipts,
            operator=user, expected_decision_revision=req.expected_decision_revision)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    if not result.get("already"):
        from .return_cards import refresh_return_cards_async
        background_tasks.add_task(refresh_return_cards_async, resolution_id)
    _schedule_feishu(background_tasks, result.pop("message", None))
    return result


@router.post("/resolutions/{resolution_id}/resend-card")
def resend_return_card(
    resolution_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """重发退货员卡片 —— 决策人的兜底入口。

    🔴 在这之前,唯一能再次发卡的动作是**改退货码**(`update_resolution` 的
       `code_changed`)。于是「名录当时是空的 / 飞书映射缺失 / 发送失败」这几种情形
       下,决策人要么眼看着明细永远停在「待执行」,要么被迫去改一个并没有变的码 ——
       而改码意味着退货员拿到的码真的变了。所以这里给一条不动业务字段的重发路径。

    门禁同决策动作(负责人 ∪ admin):它改的是「通知谁」,不是「谁能办结」。
    发卡本身走后台任务(飞书 SDK 没设超时,逐人发会把请求拖住),所以这里只做
    **同步的前置校验**,把「为什么发不出去」当场说清,不让人点完等一场空。
    """
    res = db.get(WarehouseExceptionResolution, resolution_id)
    if res is None:
        raise HTTPException(status_code=404, detail="处理明细不存在")
    exc = db.get(WarehouseException, res.exception_id)
    if exc is None:
        raise HTTPException(status_code=404, detail="异常单不存在")
    _assert_can_decide(exc, user)

    if not res.return_decision:
        raise HTTPException(status_code=400, detail="这条不是退货结论，没有退货卡")
    if res.return_done or (res.warehouse_manual_json or {}).get("return", {}).get("completed"):
        raise HTTPException(status_code=400, detail="退货已办结，不用再发卡")
    if res.return_method == "上门取件" and not (res.pickup_code or "").strip():
        raise HTTPException(status_code=400, detail="还没填退货码，填了才会通知退货员")

    handlers = service.list_return_handlers(db)
    if not handlers:
        raise HTTPException(
            status_code=400, detail="退货员名录是空的，先去云仓管理页加人")

    from . import return_cards

    background_tasks.add_task(return_cards.push_return_cards_async, res.id)
    return {"ok": True, "handlers": len(handlers)}









public_router = APIRouter(
    prefix="/api/purchase-warehouse/exception-center",
    tags=["purchase-warehouse-exception-public"],
)


@public_router.get("/{exception_id}/brief")
def exception_brief(
    exception_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """扫码速览:这堆是哪单、什么毛病、多少件、现在什么状态。

    只读、不含金额、不含供应商联系方式 —— 这是「只要登录」这个宽门禁的前提,
    往里加字段前先想清楚要不要连门禁一起收紧。
    """
    exc = db.get(WarehouseException, exception_id)
    if exc is None:
        raise HTTPException(status_code=404, detail="异常单不存在")

    kinds, truncated = service.exception_kinds(exc)
    return {
        "id": exc.id,
        "sku": exc.sku,
        "product_name": exc.product_name,
        "order_sn": exc.order_sn,
        "quantity_exception": exc.quantity_exception,
        "kinds": kinds,
        "kinds_truncated": truncated,
        "exception_detail": exc.exception_detail,
        "status": exc.status,
        "owner_name": exc.owner_name,
        "reporter_name": _reporter_name(db, exc),
        "reported_at": exc.reported_at.isoformat() if exc.reported_at else None,
    }
