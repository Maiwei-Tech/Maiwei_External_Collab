"""质检 API —— /api/purchase-warehouse/qc/*

门禁用**独立**菜单 key `warehouse_qc`(不是 "warehouse"),**只授给质检员**。
运营不需要它 —— 数量不符走的是已有的云仓异常处理台(设计 A8),运营用的是
warehouse_exception,本模块不做运营复核页。

⚠️ **本 router 下没有任何端点级角色校验。** 「继续 / 挂起」由谁决定是线下约定
   (设计 A9),代码只提供两条路并记录选了哪条 —— 不要在这里加 _assert_can_* 之类的门禁。

⚠️ 质检员还要被授 `warehouse` 菜单:样品照片走 purchase_warehouse/router.py 的
   /upload,那个 router 挂的是 require_menu("warehouse")。Q0 决策 4 选了「多授一个
   菜单」而不是「改已上线代码的门禁」—— 好处是本模块一行已上线代码都不碰。

commit/rollback 一律写在本层,service 只 add + flush(与 receiving/ 同口径)。
"""
from collections import OrderedDict
from datetime import date, datetime, time, timedelta
from io import BytesIO
from typing import Literal, Optional
from urllib.parse import quote
from uuid import UUID
import threading

from fastapi import (APIRouter, BackgroundTasks, Depends, HTTPException,
                     Query, Response)
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_any_menu, require_menu

import logging

from . import lingxing_images, service
from .models import WarehouseQcItem
from .assembly_exception_schemas import AssemblyExceptionRequest
from .quantity_schemas import (QuantityContinueRequest, QuantitySubmitRequest,
                               QuantitySaveRequest, QuantityCorrectRequest, QuantityRecoverRequest,
                               PackageGoodsSaveRequest, PackageGoodsAssignmentRequest)
from .schemas import (
    SetsRequest,
    BoardRequest,
    PrecheckRequest,
    PrintMarkRequest,
    QcExceptionRequest,
    QcOfflineConfirmRequest,
    QcReviewRequest,
    QcUrgentRequest,
    QcSaveRequest,
    QcSpecEditRequest,
    QcTerminateRequest,
    SnapshotResponse,
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/purchase-warehouse/qc",
    tags=["云仓质检"],
    dependencies=[Depends(require_menu("warehouse_qc"))],
)

from .resupply_router import router as resupply_work_router
for work_route in resupply_work_router.routes:
    router.add_api_route(work_route.path, work_route.endpoint, methods=work_route.methods)


def _assembly_exception_error(db, exc):
    from .assembly_exceptions import ReportConflict

    db.rollback()
    if isinstance(exc, ReportConflict):
        raise HTTPException(409, detail=exc.detail) from exc
    code = 403 if isinstance(exc, PermissionError) else 404 if isinstance(exc, LookupError) else 400
    detail = {"code": "not_found", "message": str(exc)} if code == 404 else str(exc)
    raise HTTPException(code, detail=detail) from exc


@router.get("/units/{unit_id}/assembly-exceptions/context")
def assembly_exception_context(
    unit_id: int, inspection_round: Optional[int] = Query(None, ge=1),
    assembly_round_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db), user: User = Depends(get_current_active_user),
):
    from .assembly_exceptions import context

    try:
        return context(db, unit_id, user, inspection_round=inspection_round,
                       assembly_round_id=assembly_round_id)
    except (ValueError, LookupError, PermissionError) as exc:
        _assembly_exception_error(db, exc)


@router.get("/units/{unit_id}/assembly-exceptions/requests/{request_id}")
def assembly_exception_request_status(
    unit_id: int, request_id: UUID,
    db: Session = Depends(get_db), user: User = Depends(get_current_active_user),
):
    from .assembly_exceptions import request_status

    try:
        return {"found": True, "report": request_status(db, unit_id, request_id, user)}
    except (ValueError, LookupError, PermissionError) as exc:
        _assembly_exception_error(db, exc)


@router.post("/units/{unit_id}/assembly-exceptions")
def report_assembly_exception(
    unit_id: int, req: AssemblyExceptionRequest, background_tasks: BackgroundTasks,
    db: Session = Depends(get_db), user: User = Depends(get_current_active_user),
):
    from .assembly_exceptions import create_report

    try:
        receipt, message = create_report(db, unit_id, req, user)
        db.commit()
    except (ValueError, LookupError, PermissionError) as exc:
        _assembly_exception_error(db, exc)
    except Exception:
        db.rollback()
        raise
    
    _schedule_feishu(background_tasks, message)
    return receipt


@router.post("/precheck")
def precheck(
    req: PrecheckRequest,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """扫快递单:只查本库,毫秒级。

    **故意不挂 response_model** —— 现场上下文字段还会随需求加,挂了 model
    忘记同步声明会被 FastAPI 静默丢掉(约定 §五①,收货的 /lookup 踩过)。
    """
    try:
        return service.precheck_package(db, req.logistics_no)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/packages/{package_id}/items", response_model=SnapshotResponse)
def snapshot_items(
    package_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """拉采购明细并落快照。**跨库查 ERP 表,前端必须异步调,不要挡快门。**"""
    try:
        result = service.snapshot_items(db, package_id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise HTTPException(status_code=500, detail=f"采购明细拉取失败: {exc}")
    result["items"] = service.list_items(db, package_id=package_id)
    return result


@router.post("/packages/{package_id}/pick")
def pick_package(
    package_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    try:
        got = service.pick_package(db, package_id, user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/home")
def qc_home(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from . import home as qc_home_mod

    try:
        got = qc_home_mod.home(db, user)
        db.commit()
        return got
    except Exception as exc:                            # noqa: BLE001
        db.rollback()
        raise HTTPException(status_code=500, detail=f"首页取数失败: {exc}")


@router.get("/entry/pickup")
def entry_pickup(
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """待取货清单；仅查看，不生成明细、取件或开工。"""
    from . import entry

    try:
        return entry.pickup(db, limit=limit, offset=offset)
    except Exception:
        logger.exception("qc.entry.pickup_failed")
        raise HTTPException(status_code=503, detail="待取货清单读取失败，请重试")


@router.get("/entry/search")
def entry_search(
    q: str = Query(..., min_length=1, max_length=255),
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """工作台统一查询；沿用质检菜单权限，历史仍走原有权限入口。"""
    from . import entry

    try:
        return entry.search(db, q, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception("qc.entry.search_failed")
        raise HTTPException(status_code=503, detail="货物与任务读取失败，请重试")


@router.get("/packages/{package_id}/readiness")
def package_readiness(
    package_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from . import home as qc_home_mod
    from .models import WarehouseQcUnit

    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.package_id == package_id)
        .all()
    )
    ids = {r.unit_id for r in rows if r.unit_id}
    if not ids:
        return {"units": {}}
    units = db.query(WarehouseQcUnit).filter(WarehouseQcUnit.id.in_(ids)).all()
    got = qc_home_mod.batch_readiness(db, units)
    scopes = {u.id: service.arrival_scope.info(db, u, got.get(u.id, {}).get("rows", []))
              for u in units}
    db.commit()                       
    return {"units": {
        str(u.id): {
            "target_sku": u.target_sku,
            "kind": u.kind,
            "status": u.status,
            **scopes[u.id],
            "board_no": u.board_no,
            
            
            
            
            
            
            
            "qc_started_by_name": u.qc_started_by_name,
            "qc_started_at": u.qc_started_at.isoformat() if u.qc_started_at else None,
            "ready": got.get(u.id, {}).get("ready"),
            "missing": got.get(u.id, {}).get("missing") or [],
            "unknown": got.get(u.id, {}).get("unknown") or [],
            
            
            
            
            
            
            
            
            "why": got.get(u.id, {}).get("why"),
        } for u in units
    }}


@router.get("/items")
def list_items(
    package_id: int | None = Query(None),
    board_no: str | None = Query(None),
    status: str | None = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """质检行列表。三个过滤器都可空。**不挂 response_model**,理由同 /precheck。"""
    return {"items": service.list_items(db, package_id=package_id,
                                        board_no=board_no, status=status)}


@router.get("/siblings")
def siblings(
    order_sn: str = Query(..., max_length=64),
    exclude: str | None = Query(None, max_length=128),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """同一 PO 下的其他包裹 —— 设计 §3.1.1 的两条提示。

    **跨库,异步调,不要挡快门。** 拿不到提示不影响质检(service 里已 fail-soft)。
    """
    return service.sibling_packages(db, order_sn, exclude_logistics_no=exclude)


@router.put("/items/{qc_item_id}")
def save_item(
    qc_item_id: int,
    req: QcSaveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """暂存质检录入。**不挂 response_model**,理由同 /precheck。"""
    try:
        got = service.save_item(db, qc_item_id, req.model_dump(exclude_unset=True), user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/items/{qc_item_id}/submit")
def submit_item(
    qc_item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """提交这一行 → 质检完成。

    ⚠️ **数量对不对得上不在这里判**(设计 A12)。一个 PO 分多箱发时
       「本箱实收」跟「整单应到」本来就不该相等 —— 报不报异常是质检员的主动动作。
    """
    try:
        got = service.submit_item(db, qc_item_id, user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/units/{unit_id}")
def save_unit(
    unit_id: int,
    req: QcSaveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """暂存质检**单元**的规格 —— 尺寸/毛重/包材/打包/说明/等级/样品照。

    这些描述的是**交付 SKU**(组合品 = 装好那一套,独立品 = 它自己),
    不是任何一个子件。点数走 PUT /items/{id}。
    """
    try:
        got = service.save_unit(db, unit_id, req.model_dump(exclude_unset=True), user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/units/{unit_id}/spec-edit")
def unit_spec_edit_info(
    unit_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """录入屏「包装后尺寸重量」卡在质检完成之后要的事实(#13):所在板的状态、
    面单是否因修改待重打、最近一次修改记录。见 service.spec_edit_info。

    🔴 单独一条,不塞进 GET /units/{id} —— 那条是入库扫面单的热路径(read_router)。
    """
    from purchase_warehouse.qc.models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="质检单元不存在")
    return service.spec_edit_info(db, unit)


@router.post("/units/{unit_id}/spec-edit")
def unit_spec_edit(
    unit_id: int,
    req: QcSpecEditRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    try:
        got = service.edit_unit_spec(db, unit_id, req.model_dump(exclude_unset=True), user)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    background_tasks.add_task(service.push_unit_to_lingxing_bg, unit_id, force=True)
    return got


@router.post("/units/{unit_id}/submit")
def submit_unit(
    unit_id: int,
    background_tasks: BackgroundTasks,
    req: Optional[QuantitySubmitRequest] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """提交本批质检；数量选填，同采购商品后到货及原余货可继续检查。

    商品数量与本批结果在同一事务落账，不将本批完成视为整张采购单完成。
    """
    from purchase_warehouse.qc.models import WarehouseQcUnit

    try:
        got = service.submit_unit(db, unit_id, user,
                                  quantity_batch=req.quantity_batch if req else None)
        if req and req.quantity_batch:
            from . import quantity_batches
            current_unit = db.get(WarehouseQcUnit, unit_id)
            got["quantity_batch"] = quantity_batches.context(db, current_unit)
            got["goods_progress"] = quantity_batches.goods_progress(db,
                {r.order_sn for r in quantity_batches._items(db, unit_id) if r.order_sn})
        if got.get("quantity_replayed"):
            db.commit()
            return got
        msg = None
        
        
        
        
        if got.get("review_follows_unit_id"):
            got["notified"] = False
            got["follows"] = got["review_follows_unit_id"]
            got["review_recipient_names"] = service.review_recipient_names(
                db, db.get(WarehouseQcUnit, got["follows"]))
            db.commit()
            return got
        if got.get("status") == "待运营确认":
            
            
            
            unit = db.get(WarehouseQcUnit, unit_id)
            service.capture_product_developer(unit)
            
            
            
            try:
                with db.begin_nested():
                    msg = service.notify_ops_review(db, unit, operator_id=user.id)
                    unit.review_msg_id = msg.id if msg is not None else None
                    if msg is None:
                        
                        
                        
                        msg = service.notify_contact_missing(
                            db, unit, who_kind="ops",
                            who_name=unit.plan_creator, operator_id=user.id)
                        got["contact_missing"] = {
                            "kind": "ops", "name": unit.plan_creator or "",
                            
                            
                            "buyer": unit.plan_purchaser or ""}
            except Exception as exc:                   # noqa: BLE001
                
                
                
                logger.exception("qc.review.notify.failed unit=%s: %s: %s",
                                 unit_id, type(exc).__name__, exc)
                msg = None
        if got.get("status") == "待运营确认":
            got["review_recipient_names"] = service.review_recipient_names(db, unit)
        db.commit()
        
        
        
        
        if got.get("status") == "待运营确认":
            background_tasks.add_task(_push_review_notice, unit_id, msg)
        else:
            _schedule_feishu(background_tasks, msg)
        got["notified"] = msg is not None
        return got
    except ValueError as exc:
        db.rollback()
        from .quantity_batches import QuantityConflict
        raise HTTPException(status_code=409 if isinstance(exc, QuantityConflict) else 400,
                            detail=str(exc))


@router.post("/units/{unit_id}/quantity-batch/continue")
def continue_quantity_batch(unit_id: int, req: QuantityContinueRequest,
                            db: Session = Depends(get_db),
                            user: User = Depends(get_current_active_user)):
    from .quantity_batches import QuantityConflict, continue_batch

    try:
        result = continue_batch(db, unit_id, req, user)
        db.commit()
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409 if isinstance(exc, QuantityConflict) else 400, str(exc)) from exc


@router.get("/units/{unit_id}/quantity-batch/requests/{request_id}")
def quantity_batch_request_status(unit_id: int, request_id: UUID,
                                 db: Session = Depends(get_db),
                                 user: User = Depends(get_current_active_user)):
    from .quantity_batches import QuantityConflict, request_status

    try:
        return request_status(db, unit_id, request_id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409 if isinstance(exc, QuantityConflict) else 400, str(exc)) from exc


def _quantity_operation(db, unit_id, request, user, action):
    from . import quantity_operations
    from .quantity_batches import QuantityConflict
    try:
        result = getattr(quantity_operations, action)(db, unit_id, request, user)
        db.commit()
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409 if isinstance(exc, QuantityConflict) else 400, str(exc)) from exc


@router.post("/units/{unit_id}/quantity-batch/save")
def save_quantity_facts(unit_id: int, req: QuantitySaveRequest, db: Session = Depends(get_db),
                        user: User = Depends(get_current_active_user)):
    return _quantity_operation(db, unit_id, req, user, "save")


@router.post("/units/{unit_id}/quantity-batch/correct")
def correct_quantity_facts(unit_id: int, req: QuantityCorrectRequest, db: Session = Depends(get_db),
                           user: User = Depends(get_current_active_user)):
    return _quantity_operation(db, unit_id, req, user, "correct")


@router.post("/units/{unit_id}/quantity-batch/recover")
def recover_quantity_work(unit_id: int, req: QuantityRecoverRequest, db: Session = Depends(get_db),
                          user: User = Depends(get_current_active_user)):
    return _quantity_operation(db, unit_id, req, user, "recover")


@router.get("/packages/{package_id}/goods-facts")
def package_goods_facts(package_id: int, db: Session = Depends(get_db),
                        user: User = Depends(get_current_active_user)):
    from . import package_goods
    try:
        return package_goods.context(db, package_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/packages/{package_id}/goods-facts")
def save_package_goods_facts(package_id: int, req: PackageGoodsSaveRequest,
                             db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    return _package_goods_operation(db, "save", package_id, req, user)


@router.post("/packages/{package_id}/goods-facts/{arrival_id}/assignment")
def assign_package_goods_fact(package_id: int, arrival_id: int, req: PackageGoodsAssignmentRequest,
                              db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    return _package_goods_operation(db, "assign", package_id, req, user, arrival_id=arrival_id)


@router.get("/packages/{package_id}/goods-facts/requests/{request_id}")
def package_goods_request(package_id: int, request_id: UUID, db: Session = Depends(get_db),
                          user: User = Depends(get_current_active_user)):
    return _package_goods_operation(db, "request_status", package_id, request_id, user)


def _package_goods_operation(db, action, package_id, request, user, *, arrival_id=None):
    from . import package_goods
    from .quantity_batches import QuantityConflict
    try:
        if action == "request_status":
            return package_goods.request_status(db, package_id, request)
        result = (package_goods.assign(db, package_id, arrival_id, request, user) if action == "assign"
                  else package_goods.save(db, package_id, request, user))
        db.commit()
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409 if isinstance(exc, QuantityConflict) else 400, str(exc)) from exc


@router.post("/units/{unit_id}/urge-ptp")
def urge_ptp(
    unit_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    try:
        got, msg = service.urge_ptp(db, unit_id, user)
        db.commit()
        
        _schedule_feishu(background_tasks, msg)
        got["notified"] = msg is not None
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/units/{unit_id}/reuse")
def unit_reuse(
    unit_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from .reuse import unit_reuse as _reuse

    try:
        return _reuse(db, unit_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/units/{unit_id}/readiness")
def unit_readiness(
    unit_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    try:
        got = service.unit_readiness(db, unit_id)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc))







@router.post("/boards")
def create_board(
    req: BoardRequest,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """扫到/输入板号即建,已存在原样返回。**不改已有板的 status。**"""
    try:
        board = service.upsert_board(db, req.board_no)
        db.commit()
        return {"board_no": board.board_no, "status": board.status}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/units/{unit_id}/load")
def load_unit(
    unit_id: int,
    req: BoardRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """把一个**质检单元**放上周转板(单元必须质检完成、board 必须装载中)。

    上板粒度是单元不是子件 —— 组合品的几个子件是一起装成一套交给组装的。
    """
    try:
        got = service.load_unit_to_board(db, unit_id, req.board_no, user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/units/{unit_id}/sets")
def apply_sets(
    unit_id: int,
    req: SetsRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """组合品:填一个套数,各子件件数按 `套 × 配比` 回填。

    分箱到货(同 SKU 多行)与未到货的子件**不填**,在 `skipped` 里点名 ——
    见 service.apply_sets 的说明:算不出就说算不出,不编。
    """
    try:
        got = service.apply_sets(db, unit_id, req.sets, user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/units/{unit_id}/unload")
def unload_unit(
    unit_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """把一件货从周转板上拿下来(仅限板还「装载中」时)。"""
    try:
        got = service.unload_unit_from_board(db, unit_id, user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/boards/{board_no}/close")
def close_board(
    board_no: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    try:
        got = service.close_board(db, board_no, user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))

















read_router = APIRouter(
    prefix="/api/purchase-warehouse/qc",
    tags=["云仓质检"],
    
    
    dependencies=[Depends(require_any_menu("warehouse_qc", "warehouse_inbound"))],
)


trace_router = APIRouter(
    prefix="/api/purchase-warehouse/qc",
    tags=["云仓追溯"],
    dependencies=[Depends(require_any_menu("warehouse_qc", "warehouse_inbound", "warehouse_admin"))],
)


@read_router.get("/sku-pack-grade")
def sku_pack_grade(
    sku: str = Query(..., max_length=255),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    got = service.get_pack_grade(db, sku)
    return got or {"sku": sku, "grade": None}


@read_router.get("/sku-images")
def sku_images(
    skus: str = Query(..., max_length=4000, description="逗号分隔,一次最多 50 个"),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from . import sku_images as _si

    return _si.sku_images(skus.split(","))


@read_router.get("/pack-options")
def pack_options(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from . import pack_options as _pack_options

    return _pack_options.options_for_workbench(db)


@read_router.get("/urgent")
def urgent_queue(
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """加急队列(愿景 §2.1)—— 还没质检完的货里,哪些该优先做。

    两个来源合起来:**系统自动**(收货满 N 小时未质检完,阈值是配置项、
    实时算不落库)+ **客户催办**(人工标记)。人工的排在自动的前面 ——
    客户在等比「放久了」更急;同类之间等得最久的在前。

    每条都带 `staging_location` —— 愿景原话是客户催办的货
    「质检员能查到它在哪个货架」。
    """
    from purchase_warehouse.qc import trace as _trace

    return _trace.urgent_queue(db, limit=limit)


@router.post("/packages/{package_id}/urgent")
def mark_urgent(
    package_id: int,
    req: QcUrgentRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """本箱人工加急；新建时可安排负责人，重试或修改原因不覆盖后续分工。"""
    from purchase_warehouse.qc import trace as _trace
    from purchase_warehouse.urgency import assignment_notify, assignment_service

    notifications = []

    def save(event):
        got = _trace.mark_urgent(db, package_id, req.reason or "", user)
        if got["created"]:
            assignment, message_id = assignment_service.initialize(
                db, "package", got["flag_id"], req.assignee_id, user, parent_request=event.request_id)
            if message_id:
                notifications.append((message_id, assignment.id))
        got["assignment"] = assignment_service.summaries(db, "package", [got["flag_id"]])[got["flag_id"]]
        return {**got, "notified": bool(notifications), "notified_count": len(notifications)}

    try:
        got, replayed = assignment_service.run_request(
            db, req.request_id, {"package_id": package_id, **req.model_dump(mode="json", exclude={"request_id"})},
            user, "mark_package", save)
        db.commit()
        for message_id, assignment_id in notifications:
            background_tasks.add_task(assignment_notify.deliver, message_id, assignment_id)
        return {**got, "replayed": replayed}
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        db.rollback()
        logger.exception("qc.urgent.save_failed package_id=%s", package_id)
        raise HTTPException(503, "保存结果未确认，请先核对本次请求结果")


@router.delete("/packages/{package_id}/urgent")
def cancel_urgent(
    package_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """撤销催办。**不删行** —— 谁催的、谁撤的是追责依据。"""
    from purchase_warehouse.qc import trace as _trace

    got = _trace.cancel_urgent(db, package_id, user)
    db.commit()
    return got


@trace_router.get("/recent-orders")
def recent_orders(
    limit: int = Query(30, ge=1, le=100),
    q: str = Query("", max_length=64),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from . import trace as _trace

    return _trace.recent_orders(db, limit=limit, q=q)


@trace_router.get("/trace/search")
def trace_search(
    q: str = Query("", max_length=255),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc import trace as _trace

    from .trace_exceptions import detail_access
    return detail_access(db, _trace.search(db, q), _user)


@trace_router.get("/trace/resolve")
def trace_resolve(
    kind: str = Query("text", pattern="^(text|package|unit|kid|board)$"),
    value: str = Query(..., min_length=1, max_length=255),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """按已解析的标签身份只读追溯；不接收二维码 URL 或凭证。"""
    from . import trace as _trace

    try:
        from .trace_exceptions import detail_access
        return detail_access(db, _trace.resolve_label(db, kind=kind, value=value), _user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception("qc.trace.resolve_failed")
        raise HTTPException(status_code=503, detail="追溯记录读取失败，请重试")


@trace_router.get("/trace")
def trace(
    logistics_no: str = Query("", max_length=128),
    order_sn: str = Query("", max_length=64),
    sku: str = Query("", max_length=255),
    ptp_sn: str = Query("", max_length=64),
    board_no: str = Query("", max_length=64),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc import trace as _trace

    from .trace_exceptions import detail_access
    return detail_access(db, _trace.trace(db, logistics_no=logistics_no, order_sn=order_sn,
                        sku=sku, ptp_sn=ptp_sn, board_no=board_no), _user)







@router.get("/history")
def qc_history(
    scope: str = Query("mine", pattern="^(mine|all)$"),
    q: str = Query("", max_length=128),
    days: int = Query(service.HISTORY_DEFAULT_DAYS, ge=1, le=90),
    limit: int = Query(60, ge=1, le=service.HISTORY_MAX),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    uid: Optional[int] = user.id
    if scope == "all":
        if not _can_see_all_history(db, user):
            raise HTTPException(
                status_code=403,
                detail="查看全员记录需「云仓管理」菜单权限，请联系管理员开通")
        uid = None
    return service.history(db, uid=uid, q=q, days=days, limit=limit)


def _can_see_all_history(db: Session, user: User) -> bool:
    """有没有「云仓管理」菜单 —— 判据照抄 card_handlers._can_review。

    ⚠️ **fail-closed**:查不出权限当作没有。宁可让主管去网页上再点一次,
       也不能因为一次查询失败就把全员数据摊开。
    """
    from auth.utils import is_admin
    from portal.router import get_user_visible_menu_keys

    try:
        if is_admin(user):
            return True
        return "warehouse_admin" in set(get_user_visible_menu_keys(user, db) or [])
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.history.acl_lookup_failed uid=%s: %s", user.id, exc)
        return False













def _records_filters(
    q: str = Query("", max_length=128),
    status: str = Query("", max_length=16),
    operator: str = Query("", max_length=120),
    date_from: Optional[date] = Query(None, description="起始日(含)"),
    date_to: Optional[date] = Query(None, description="结束日(含)"),
) -> dict:
    """列表与导出共用的筛选参数(照收货 `_filters`)。

    date_to 对用户是**含当天**的,内部转成开区间(+1 天)—— 否则选「到 9-20」会漏掉
    9-20 当天的记录。两个都不给 = 不限时间(「近 7 天」是电脑页的默认值,不是后端的)。
    """
    return {
        "q": q,
        "status": status,
        "operator": operator,
        "date_from": datetime.combine(date_from, time.min) if date_from else None,
        "date_to": (datetime.combine(date_to, time.min) + timedelta(days=1)
                    if date_to else None),
    }


@router.get("/records")
def qc_records(
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=service.RECORDS_PAGE_MAX),
    f: dict = Depends(_records_filters),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """质检记录(全量:在做的 / 等确认的 / 已完成的 / 预检过的子件),按时间倒序。

    回 `{total, rows}`;一行是一个质检单元,或一件预检过的子件(`row_type`)。
    """
    try:
        return service.records(db, offset=offset, limit=limit, **f)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/records/export")
def qc_records_export(
    f: dict = Depends(_records_filters),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """按当前筛选导出 xlsx,列与电脑页表格相同。与列表共用筛选,导出的就是看到的。

    最多导 `service.RECORDS_EXPORT_MAX` 条(最新的)。命中总数与实际导出条数放进响应头
    `X-Records-Total` / `X-Records-Exported`,前端据此说出截断 —— 不许静默少导。
    """
    try:
        content, total = service.export_records_xlsx(db, **f)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    filename = f"质检记录_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "X-Records-Total": str(total),
            "X-Records-Exported": str(min(total, service.RECORDS_EXPORT_MAX)),
        },
    )


@router.get("/lingxing-image/{file_id}")
def lingxing_image(file_id: int, db: Session = Depends(get_db),
                   _user: User = Depends(get_current_active_user)):
    """See the collaboration README for environment and data scope."""
    if file_id <= 0:
        raise HTTPException(status_code=400, detail="file_id 不合法")

    
    
    hit = lingxing_images.load_qc_image(file_id)
    if hit is None:
        
        raise HTTPException(status_code=404, detail="领星里取不到这张图")

    blob, mime = hit
    return Response(content=blob, media_type=mime,
                    
                    headers={"Cache-Control": "private, max-age=86400"})


@router.post("/units/{unit_id}/offline-confirm")
def offline_confirm(
    unit_id: int,
    req: QcOfflineConfirmRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc.models import WarehouseQcUnit

    try:
        got = service.offline_confirm(
            db, unit_id, offline_by=req.offline_by, note=req.note, user=user)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()                                                  

    unit = db.get(WarehouseQcUnit, unit_id)
    try:
        
        push = service._push_and_settle(db, unit, force=bool(got.get("reconfirm")))
    except Exception as exc:                                     # noqa: BLE001
        
        logger.exception("qc.review.offline.push_failed unit=%s: %s", unit_id, exc)
        push = {"ok": False, "msg": str(exc)}
    db.commit()                                                  

    msg = None
    try:
        with db.begin_nested():
            msg = service.notify_offline_confirmed(
                db, unit, lingxing_ok=bool(push.get("ok")),
                lingxing_msg=str(push.get("msg") or ""), operator_id=user.id)
    except Exception as exc:                                     # noqa: BLE001
        logger.exception("qc.review.offline.notify_failed unit=%s: %s", unit_id, exc)
    db.commit()                                                  

    _schedule_feishu(background_tasks, msg)
    
    
    background_tasks.add_task(_refresh_review_cards, unit_id, True)

    got["notified"] = msg is not None
    got["lingxing"] = {"ok": bool(push.get("ok")), "msg": str(push.get("msg") or "")}
    return got


@router.post("/units/{unit_id}/terminate")
def terminate_unit(
    unit_id: int,
    req: QcTerminateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """旧页面不可绕过原处理意见与仓库整轮核对；历史服务仍供追溯。"""
    raise HTTPException(409, "旧结束入口已停用，请从原异常处理意见核对本轮全部实物后收尾")


@router.post("/units/{unit_id}/withdraw")
def withdraw_review(
    unit_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc import cards

    try:
        got = service.withdraw_review(db, unit_id, user)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    ids = got.pop("card_message_ids", None) or []
    card = cards.void_card(got.get("target_sku"), who=_display_name(user),
                           when=datetime.now().strftime("%m-%d %H:%M"))
    db.commit()
    if ids:
        background_tasks.add_task(_retire_review_cards, unit_id, ids, card)
    return got


@router.post("/units/{unit_id}/reopen")
def reopen_for_reconfirm(
    unit_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc import cards

    try:
        got = service.reopen_for_reconfirm(db, unit_id, user)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    ids = got.pop("card_message_ids", None) or []
    card = cards.void_card(got.get("target_sku"), who=_display_name(user),
                           when=datetime.now().strftime("%m-%d %H:%M"),
                           note="质检修改尺寸重量，重新提交后另行通知。")
    db.commit()
    if ids:
        background_tasks.add_task(_retire_review_cards, unit_id, ids, card)
    return got


@router.post("/boards/{board_no}/reopen")
def reopen_board(
    board_no: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    try:
        got = service.reopen_board(db, board_no, user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@read_router.get("/boards")
def list_boards(
    limit: int = Query(8, ge=1, le=50),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """还开着的板(装载中)+ 各自件数 —— 上板页的「选板」列表。"""
    return {"boards": service.list_loading_boards(db, limit)}


@read_router.get("/boards/{board_no}")
def get_board(
    board_no: str,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """板 + 板上的货 —— 封板确认页、面单打印、入库上架都要它。"""
    try:
        return service.get_board(db, board_no)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@read_router.get("/units/{unit_id}")
def get_unit(
    unit_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """按 id 取质检单元 —— **入库(049)扫 10×10 面单条码后走这条**。

    条码编码的就是这个 id(设计 §5.2)。响应含入库要用的八项:交付 SKU / 数量 /
    尺寸毛重 / 包材打包 / 等级 / 板号 / 采购单号 / 质检员与时间(设计 §5.4)。

    🔴 本端点必须留在 **read_router** 上 —— 它的门禁是
       require_any_menu("warehouse_qc", "warehouse_inbound"),给入库预留。
       挪回主 router 不行:FastAPI 依赖是**叠加**不是覆盖,主 router 的严门禁
       照样先跑,049 还是 403。
    """
    from purchase_warehouse.qc.models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="质检单元不存在")
    return service.unit_detail(db, unit, include_order_progress=True, include_assembly_exceptions=True)


@read_router.get("/items/{qc_item_id}")
def get_item(
    qc_item_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    try:
        return service.get_item(db, qc_item_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))






























review_router = APIRouter(
    prefix="/api/purchase-warehouse/qc",
    tags=["云仓质检"],
)


def _has_menu(db: Session, user: User, key: str) -> bool:
    """这个人有没有某个菜单 key(admin 恒真)。判据照 `_can_see_all_history`:
    查失败 fail-closed —— 宁可 403 让他再点一次,不能因为一次查询失败把口子放开。"""
    from auth.utils import is_admin
    from portal.router import get_user_visible_menu_keys

    try:
        if is_admin(user):
            return True
        return key in set(get_user_visible_menu_keys(user, db) or [])
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.review.acl_lookup_failed uid=%s key=%s: %s",
                       getattr(user, "id", None), key, exc)
        return False


@review_router.post("/units/{unit_id}/push-lingxing")
def push_lingxing(
    unit_id: int,
    background_tasks: BackgroundTasks,
    background: int = 0,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc.models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="质检单元不存在")
    if not (service.can_review(db, unit, user) or _has_menu(db, user, "warehouse_qc")):
        raise HTTPException(
            status_code=403,
            detail="这单新品不归你确认,回写领星只能由产品开发人、采购计划发起人、质检员或管理员操作")
    
    
    
    if background:
        from datetime import datetime

        prev = unit.lingxing_json if isinstance(unit.lingxing_json, dict) else {}
        
        
        if service.lingxing_state(prev) == "pending":
            return {"ok": None, "pending": True, "msg": "领星正在后台同步"}
        
        
        unit.lingxing_json = {**prev, "pending": True, service.LINGXING_AUTO_MARK: 1,
                              "queued_at": datetime.now().isoformat(timespec="seconds")}
        db.commit()
        background_tasks.add_task(service.push_unit_to_lingxing_bg, unit.id)
        return {"ok": None, "pending": True, "msg": "已交给后台同步领星"}
    got = service._push_and_settle(db, unit)
    db.commit()
    return got


def _my_pending_units(db: Session, q, user) -> list:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import func, or_

    from purchase_warehouse.qc.models import WarehouseQcUnit

    mine = service.review_names(user)
    if not mine:
        return []           
    names = sorted(mine)
    rows = q.filter(or_(
        func.trim(WarehouseQcUnit.product_developer).in_(names),
        func.trim(WarehouseQcUnit.plan_creator).in_(names),
        func.trim(WarehouseQcUnit.plan_purchaser).in_(names),
    )).all()
    buyer_only = [u for u in rows if not (mine & set(service.review_owner_names(u)))]
    active = service.active_owner_names(
        db, [n for u in buyer_only for n in service.review_owner_names(u)])
    return [u for u in rows
            if service.owns_review(db, mine, developer=u.product_developer,
                                   creator=u.plan_creator, purchaser=u.plan_purchaser,
                                   active=active)]


@review_router.get("/review/pending-count")
def review_pending_count(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """侧栏只提醒本人负责的待确认事项，管理员也按负责人身份统计。"""
    from purchase_warehouse.qc.models import WarehouseQcUnit

    q = db.query(WarehouseQcUnit).filter(WarehouseQcUnit.status == "待运营确认")
    return {"count": len(_my_pending_units(db, q, user))}


def _review_scope(user, scope: str) -> bool:
    from auth.utils import is_admin

    can_view_all = is_admin(user)
    if scope == "all" and not can_view_all:
        raise HTTPException(status_code=403, detail="只有管理员可以查看全部新品确认")
    return can_view_all


def _review_unit_detail(db: Session, unit, *, is_mine: bool, can_view_all: bool,
                        prev_confirmed=None) -> dict:
    data = service.unit_detail(db, unit)
    data.update({
        "review_round": service.review_round(unit),
        "prev_confirmed": prev_confirmed,
        "product_developer": unit.product_developer,
        "is_mine": is_mine,
        "can_review": unit.status == "待运营确认" and (is_mine or can_view_all),
        "can_view_all": can_view_all,
    })
    return data


@review_router.get("/review/pending")
def review_pending(
    scope: Literal["mine", "all"] = "mine",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """默认只看本人负责的待确认事项；管理员可以显式切到全部。"""
    from purchase_warehouse.qc.models import WarehouseQcUnit

    can_view_all = _review_scope(user, scope)
    q = (db.query(WarehouseQcUnit).filter(WarehouseQcUnit.status == "待运营确认")
         .order_by(WarehouseQcUnit.qc_at.desc()))
    if scope == "all":
        total = q.count()
        rows = q.limit(200).all()
        mine_ids = {u.id for u in _my_pending_units(
            db, q.filter(WarehouseQcUnit.id.in_([u.id for u in rows])), user)} if rows else set()
    else:
        mine = _my_pending_units(db, q, user)
        total = len(mine)
        rows = mine[:200]
        mine_ids = {u.id for u in rows}
    notes = service.reconfirm_notes(db, [u.id for u in rows])
    return {
        "scope": scope, "can_view_all": can_view_all, "total": total,
        "units": [_review_unit_detail(db, u, is_mine=u.id in mine_ids,
                                      can_view_all=can_view_all, prev_confirmed=notes.get(u.id))
                  for u in rows],
    }




REVIEW_HISTORY_ACTIONS = ("approve", "reject", "offline_confirm", "withdraw", "reopen")


def _review_event_detail(event, status) -> dict:
    return {
        "id": event.id, "unit_id": event.unit_id,
        "target_sku": event.target_sku, "target_product_name": event.target_product_name,
        "plan_sn": event.plan_sn, "plan_creator": event.plan_creator,
        "action": event.action, "via": event.via, "actor_name": event.actor_name,
        "reason": event.reason, "offline_by_name": event.offline_by_name,
        "offline_note": event.offline_note, "sibling_of_unit_id": event.sibling_of_unit_id,
        "at": event.created_at.isoformat() if event.created_at else None, "unit_status": status,
    }


@review_router.get("/review/history")
def review_history(
    days: int = Query(90, ge=1, le=365),
    limit: int = Query(200, ge=1, le=500),
    scope: Literal["mine", "all"] = "mine",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """我负责事项的确认记录（含同伴处理）；管理员可显式查看全量记录。"""
    from datetime import datetime, timedelta

    from sqlalchemy import func, or_

    from purchase_warehouse.qc.models import WarehouseQcReviewEvent, WarehouseQcUnit

    can_view_all = _review_scope(user, scope)
    since = datetime.now() - timedelta(days=days)
    q = (db.query(WarehouseQcReviewEvent, WarehouseQcUnit.product_developer,
                  WarehouseQcUnit.plan_purchaser)
         .outerjoin(WarehouseQcUnit, WarehouseQcUnit.id == WarehouseQcReviewEvent.unit_id)
         .filter(WarehouseQcReviewEvent.created_at >= since,
                 WarehouseQcReviewEvent.action.in_(REVIEW_HISTORY_ACTIONS))
         .order_by(WarehouseQcReviewEvent.created_at.desc(),
                   WarehouseQcReviewEvent.id.desc()))
    if scope == "all":
        total = q.count()
        rows = [r[0] for r in q.limit(limit).all()]
    else:
        mine = service.review_names(user)
        if not mine:
            return {"scope": scope, "can_view_all": can_view_all, "total": 0, "events": []}
        names = sorted(mine)
        
        
        cand = q.filter(or_(func.trim(WarehouseQcReviewEvent.plan_creator).in_(names),
                            func.trim(WarehouseQcUnit.product_developer).in_(names),
                            func.trim(WarehouseQcUnit.plan_purchaser).in_(names))).all()
        primaries = [(dev or "", ev.plan_creator or "") for ev, dev, _buyer in cand]
        active = service.active_owner_names(
            db, [n for pair in primaries if not (mine & {p.strip() for p in pair})
                 for n in pair])
        mine_events = [ev for ev, dev, buyer in cand
                       if service.owns_review(db, mine, developer=dev, creator=ev.plan_creator,
                                              purchaser=buyer, active=active)]
        total = len(mine_events)
        rows = mine_events[:limit]

    status_by_unit = {}
    ids = {r.unit_id for r in rows}
    if ids:
        for unit_id, status in (db.query(WarehouseQcUnit.id, WarehouseQcUnit.status)
                                .filter(WarehouseQcUnit.id.in_(ids)).all()):
            status_by_unit[unit_id] = status
    return {
        "scope": scope, "can_view_all": can_view_all, "total": total,
        "events": [_review_event_detail(r, status_by_unit.get(r.unit_id)) for r in rows],
    }


@review_router.get("/review/units/{unit_id}")
def review_unit_detail(
    unit_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """通知深链的只读详情；已处理、撤回后的单仍可按负责人身份回看。"""
    from auth.utils import is_admin
    from purchase_warehouse.qc.models import WarehouseQcReviewEvent, WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="质检单元不存在")
    can_view_all = is_admin(user)
    is_mine = service.unit_belongs_to(db, unit, user)
    if not (is_mine or can_view_all):
        raise HTTPException(status_code=403, detail="这单新品不归你确认，无法查看资料")
    data = _review_unit_detail(db, unit, is_mine=is_mine, can_view_all=can_view_all,
                               prev_confirmed=service.reconfirm_note(db, unit))
    events = (db.query(WarehouseQcReviewEvent)
              .filter(WarehouseQcReviewEvent.unit_id == unit.id,
                      WarehouseQcReviewEvent.action.in_(REVIEW_HISTORY_ACTIONS))
              .order_by(WarehouseQcReviewEvent.created_at.desc(), WarehouseQcReviewEvent.id.desc())
              .all())
    data["review_events"] = [_review_event_detail(e, unit.status) for e in events]
    return data










@review_router.post("/units/{unit_id}/review")
def review_unit(
    unit_id: int,
    req: QcReviewRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc.models import WarehouseQcUnit

    target = db.get(WarehouseQcUnit, unit_id)
    if target is None:
        raise HTTPException(status_code=404, detail="质检单元不存在")
    if not service.can_review(db, target, user):
        raise HTTPException(status_code=403,
                            detail="这单新品不归你确认,只能由产品开发人、采购计划发起人或管理员确认")

    try:
        got = service.review_unit(
            db, unit_id, approve=req.approve, reason=req.reason, user=user, via="web",
            round_token=req.round,
        )
        forced = bool(req.approve and got.get("reconfirm"))
        
        result_notices = []
        try:
            from .review_notifications import create_result_notices

            with db.begin_nested():
                unit = db.get(WarehouseQcUnit, unit_id)
                result_notices = create_result_notices(
                    db, unit, settled_siblings=got.get("settled_siblings", []),
                    approve=req.approve, operator_id=user.id,
                )
        except Exception:
            logger.exception("qc.review.peer_notify.failed unit=%s", unit_id)
        msg = None
        
        
        
        
        
        
        
        try:
            with db.begin_nested():
                unit = db.get(WarehouseQcUnit, unit_id)
                msg = (service.notify_qc_approved(db, unit, operator_id=user.id)
                       if req.approve
                       else service.notify_qc_rejected(db, unit, operator_id=user.id))
        except Exception as exc:                       # noqa: BLE001
            logger.exception("qc.review.result_notify.failed unit=%s approve=%s: %s",
                             unit_id, req.approve, exc)
            msg = None
        db.commit()
        
        _schedule_feishu(background_tasks, msg)
        
        
        
        background_tasks.add_task(_refresh_review_cards, unit_id, bool(req.approve))
        if result_notices:
            from .review_notifications import push_notice

            for notice in result_notices:
                background_tasks.add_task(push_notice, notice.id)
        got["result_notice_count"] = len(result_notices)
        if forced:
            
            background_tasks.add_task(service.push_unit_to_lingxing_bg, unit_id, force=True)
            got["lingxing"] = {"ok": None, "pending": True, "msg": "已交给后台同步领星"}
        got["notified"] = msg is not None
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


def _push_review_notice(unit_id: int, msg) -> None:
    """后台:先试卡片,不成再走富文本。**用独立 Session**(后台任务不在请求里)。"""
    import database

    from purchase_warehouse.qc import card_push
    from purchase_warehouse.qc.models import WarehouseQcUnit

    SessionLocal = database.SessionLocal
    sent = 0
    if SessionLocal is not None:
        db = SessionLocal()
        try:
            unit = db.get(WarehouseQcUnit, unit_id)
            
            
            if unit is None or unit.status != "待运营确认":
                logger.info("qc.review.notice.skipped unit=%s status=%s",
                            unit_id, getattr(unit, "status", None))
                return
            sent = card_push.push_review_card(db, unit)
            db.commit()
        except Exception as e:                         # noqa: BLE001
            db.rollback()
            print(f"[qc-card] 发卡失败,回落富文本: {e}")
        finally:
            db.close()
    if sent:
        
        
        _mark_pushed(msg)
        return
    if msg is not None:
        from messages.router import _push_feishu_async

        _push_feishu_async(msg.id)


def _mark_pushed(msg) -> None:
    """卡片已发 → 把站内信标成「已推飞书」,免得别处又推一遍富文本。"""
    if msg is None:
        return
    import database
    from datetime import datetime

    from messages.models import Message

    SessionLocal = database.SessionLocal
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        row = db.get(Message, msg.id)
        if row is not None and not row.feishu_pushed_at:
            row.feishu_pushed_at = datetime.now()
            db.commit()
    except Exception:                                  # noqa: BLE001
        db.rollback()
    finally:
        db.close()


def _refresh_review_cards(unit_id: int, approved: bool) -> None:
    """后台:把这一单已发出的飞书卡片改成「已处理」。整段 fail-soft。"""
    import database

    from purchase_warehouse.qc import card_push
    from purchase_warehouse.qc.models import WarehouseQcUnit

    SessionLocal = database.SessionLocal
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        unit = db.get(WarehouseQcUnit, unit_id)
        if unit is None:
            return
        card_push.refresh_review_cards(
            db, unit, approved=approved,
            who=unit.review_user_name or "",
            when=(unit.review_at.strftime("%m-%d %H:%M") if unit.review_at else ""),
            reason=unit.review_reason or "",
            
            
            offline_by=unit.review_offline_by_name or "",
            offline_note=unit.review_offline_note or "")
    except Exception as e:                             # noqa: BLE001
        print(f"[qc-card] 刷新卡片失败(不影响业务状态): {e}")
    finally:
        db.close()


def _display_name(user) -> str:
    """作废卡片上写的「质检 某某」—— 与 service 记人名同一口径(full_name,没有就 username)。"""
    return getattr(user, "full_name", None) or getattr(user, "username", None) or ""


def _retire_review_cards(unit_id: int, message_ids, card) -> None:
    """后台:撤回 / 重新确认之后,把**那时**已发出的确认卡片改成终态「已撤回」(没有按钮)。

    消息 id 是 service 在事务里抄下来的快照,不回头读 review_card_json —— 撤回后马上重新提交的话,
    新一轮的卡片会先写进去,读现值就会把刚发出去的新卡改成「已撤回」。
    也不复用 _refresh_review_cards:那个按 review_user_* 画「已通过 / 已驳回」,这里两样都不是。
    整段 fail-soft:改不动只是卡片停在旧样子 —— 旧按钮点了也批不下去(轮次对不上)。
    """
    from feishu.service import update_card

    for mid in message_ids or []:
        try:
            res = update_card(mid, card) or {}
        except Exception as exc:                       # noqa: BLE001
            logger.warning("qc.review.card.retire_failed unit=%s mid=%s: %s", unit_id, mid, exc)
            continue
        if not res.get("ok"):
            logger.warning("qc.review.card.retire_failed unit=%s mid=%s: %s",
                           unit_id, mid, res.get("error"))


def _schedule_feishu(background_tasks: BackgroundTasks, msg) -> None:
    """把飞书推送挂进 BackgroundTasks。

    ⚠️ `notify_exception_owner` 只建 messages.Message 行,`push_feishu=True` 是个
       **哑标志** —— 真正的推送只由 `_push_feishu_async` 完成,而它只被 HTTP 端点
       add_task 触发,**没有任何 job 扫 messages 表**。漏了这一步:行建了、
       飞书永远不响、且静默无感。

    这份是 exception_center/router.py 那个同名函数的**有意重复**,不是遗漏 ——
    跨模块 import 别人的 `_` 私有函数没有兼容承诺,046 哪天重构就断。
    """
    if msg is None:
        return
    from messages.router import _push_feishu_async

    background_tasks.add_task(_push_feishu_async, msg.id)


@router.get("/units/{unit_id}/exception-assignees")
def exception_assignees(
    unit_id: int,
    q: str = "",
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """报异常时的负责人候选。

    🔴 挂在**主 router**(require_menu("warehouse_qc"))而不是 read_router ——
       read_router 放宽门禁是给入库 049 预留的,而 049 不需要负责人候选。
    🔴 不要让前端去打 /exception-center/assignee-options:那个 router 整体挂
       require_menu("warehouse_exception")。质检组今天有这个 key,但不该把它变成依赖。
    """
    try:
        return service.exception_assignees(db, unit_id, q)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/items/{qc_item_id}/precheck")
def precheck_item(
    qc_item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    try:
        got = service.precheck_item(db, qc_item_id, user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/items/{qc_item_id}/report-exception")
def report_exception(
    qc_item_id: int,
    req: QcExceptionRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """质检报异常 → 建到已有的云仓异常处理台,负责人给运营(设计 A8)。

    报完由质检员选「继续」还是「挂起」—— **系统不判定谁有权选**(设计 A9)。
    """
    try:
        result = service.report_exception(db, qc_item_id, req.model_dump(), user)
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception("qc.exception.report_failed item=%s", qc_item_id)
        raise HTTPException(status_code=500, detail="报异常保存回执暂不明确，请保留原内容并核对上次结果") from exc

    if result is None:
        
        
        raise HTTPException(
            status_code=503,
            detail="已按你的选择记录(继续/挂起),但异常处理台暂不可用、异常单没建上,"
                   "请口头上报或稍后重试",
        )
    msg = result.pop("message", None)
    if msg is not None and req.photos:
        from .termination import push_notice

        background_tasks.add_task(push_notice, msg.id)
    else:
        _schedule_feishu(background_tasks, msg)
    ids = result.pop("card_message_ids", [])
    if ids:
        from . import cards
        item = db.get(WarehouseQcItem, qc_item_id)
        card = cards.notice_card("本次到货已暂停",
                                 ["质检正在等待异常处理意见，原资料确认已失效。",
                                  "恢复后会重新提交资料确认。"], template="grey")
        background_tasks.add_task(_retire_review_cards, item.unit_id, ids, card)
    return result


@router.post("/items/{qc_item_id}/resume")
def resume_item(
    qc_item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """挂起 → 质检中(运营在异常处理台处理完之后)。"""
    try:
        got = service.resume_item(db, qc_item_id, user)
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/labels")
def labels(
    ids: str = Query("", max_length=2048),
    board_no: str = Query("", max_length=64),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from .pdf import material_label_layout

    units = service.list_units_for_label(db, ids=ids, board_no=board_no)
    return {"units": [dict(u, material_label=material_label_layout(u)) for u in units]}


@router.get("/print-queue")
def print_queue(
    q: str = Query("", max_length=128),
    qc_user: str = Query("", max_length=120),
    days: int = Query(7, ge=1, le=365),
    only_unprinted: bool = Query(False),
    group_by: str = Query("person", max_length=8),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """打印台的待打清单 —— 默认按**人**分组,最近做完的排最前。

    现场是「手机上质检 → 走到电脑前打印」:到电脑前时人手上既没有单元号、
    也不一定记得板号,所以这里回的是待办清单,不是精确取数
    (精确取数仍是 `GET /labels`,打印预览走它)。

    `group_by=person`(默认)按质检员分,`group_by=board` 按板分、未上板那组置顶。
    非法值退回 `person`,**不报 422** —— 一个视角参数拼错不该让整个打印台白屏。
    每个组带 `kind` 判别键,前端据此分叉,不许靠 `board_no` 是不是 null 去猜。

    响应里的 `just_closed` 是**另一条路**:刚封板、组装单还没打的板。它不吃
    搜索 / 质检员 / 只看未打这三个筛子,也不进 groups —— 详见 service 里的红字。

    **不带 barcode_svg** —— 列表不渲染条码,带上会把响应撑大几十倍。
    """
    return service.list_print_queue(
        db,
        q=q,
        qc_user=qc_user,
        days=days,
        only_unprinted=only_unprinted,
        group_by=group_by,
    )


@router.post("/print-marks")
def print_marks(
    req: PrintMarkRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """记 / 撤「打印过了」。没有它,交接班的人分不清哪些打过,只能重打或漏打。"""
    try:
        got = service.mark_printed(
            db,
            kind=req.kind,
            user=user,
            unit_ids=req.unit_ids,
            board_no=req.board_no or "",
            undo=req.undo,
            item_ids=req.item_ids,
        )
        db.commit()
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/labels.pdf")
def labels_pdf(
    view: str = Query("label", max_length=8),
    ids: str = Query("", max_length=2048),
    board_no: str = Query("", max_length=64),
    tags: str = Query("", max_length=4096),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from fastapi import Response

    from . import pdf as qc_pdf

    if view not in ("label", "tag"):
        raise HTTPException(status_code=400, detail=f"未知的打印类型「{view}」")

    units = service.list_units_for_label(db, ids=ids, board_no=board_no)

    if view == "tag" and tags:
        want = {}
        for part in tags.split(","):
            k, _, v = part.partition(":")
            if k.strip().isdigit() and v.strip().isdigit():
                want[int(k)] = int(v)
        for u in units:
            if u.get("id") in want:
                u["_tag_count"] = want[u["id"]]

    try:
        blob = qc_pdf.build_pdf(units, view)
    except Exception as exc:                                # noqa: BLE001
        logger.exception("生成打印 PDF 失败 view=%s ids=%s", view, ids)
        raise HTTPException(status_code=500, detail=f"PDF 生成失败: {exc}")

    
    
    name = "qc-label" if view == "label" else "qc-tag"
    return Response(
        content=blob,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'},
    )


@router.get("/kid-labels.pdf")
def kid_labels_pdf(
    ids: str = Query("", max_length=1024),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """子件 100×100 标签(批次 D)—— `ids` 是**点数行** id,逗号分隔,每个子件一页。

    电脑「质检打印」上打(拍板 18:手机上不放打印按钮)。只收组合品的子件行,
    一个都不剩时回 400 说清原因,而不是给一份空 PDF。版式见 `qc/kid_label_pdf.py`。
    """
    from fastapi import Response

    from . import kid_label_pdf

    want = [int(p) for p in ids.split(",") if p.strip().isdigit()]
    kids = service.kid_label_rows(db, want)
    if not kids:
        raise HTTPException(status_code=400,
                            detail="没有可打印的子件（仅组合品的子件有子件标签）")
    try:
        blob = kid_label_pdf.build_pdf(kids)
    except Exception:                                       # noqa: BLE001
        logger.exception("生成子件标签 PDF 失败 ids=%s", ids)
        raise HTTPException(status_code=500, detail="子件标签生成失败，请稍后重试")
    return Response(
        content=blob,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="qc-kid-label.pdf"'},
    )


@router.get("/boards/{board_no}/sheet.pdf")
def board_sheet_pdf(
    board_no: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from datetime import datetime
    from urllib.parse import quote

    from fastapi import Response

    from config import config

    from purchase_warehouse.assembly import router as assembly_router
    from purchase_warehouse.assembly import service as assembly_service

    from . import sheet_pdf

    try:
        got = service.get_board(db, board_no)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    qr_url, qr_note = "", ""
    try:
        tok = assembly_service.issue_token(db, board_no, user)
        db.commit()
        base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
        
        
        
        qr_url = (f"{base}{assembly_router.ASSEMBLY_PAGE_PATH}"
                  f"?board={quote(board_no)}#t={tok.token}")
    except assembly_service.AssemblyError as exc:
        db.rollback()
        qr_note = str(exc)                     
    except Exception as exc:                                   # noqa: BLE001
        db.rollback()
        logger.exception("组装单签发凭证失败 board=%s", board_no)
        qr_note = "凭证签发失败,请重印"
        del exc

    try:
        blob = sheet_pdf.build_pdf(
            got.get("board") or {}, got.get("units") or [],
            qr_url=qr_url, qr_note=qr_note,
            printed_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )
    except Exception as exc:                                   # noqa: BLE001
        logger.exception("生成组装单 PDF 失败 board=%s", board_no)
        raise HTTPException(status_code=500, detail=f"PDF 生成失败: {exc}")

    
    
    safe = "".join(ch for ch in board_no if ch.isalnum() or ch in "-_") or "board"
    return Response(
        content=blob,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="assembly-{safe}.pdf"'},
    )
