"""采购处理范围与仓库整轮实物核对共用原异常，不执行ERP业务。"""
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.exc import IntegrityError

from auth.dependencies import get_current_active_user
from database import get_db
from . import workflow
from .workflow_schemas import RoundRequest, ScopeRequest, OpinionScopeRequest

router = APIRouter()


def _call(db, fn, *args):
    try:
        return fn(db, *args)
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(403, str(exc)) from exc
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, str(exc)) from exc
    except (workflow.Conflict, ValueError, IntegrityError) as exc:
        db.rollback()
        message = "此请求已被记录，请先核对原回执" if isinstance(exc, IntegrityError) else str(exc)
        raise HTTPException(409, message) from exc


@router.get("/work-requests/{request_id}")
def work_request(request_id: UUID, db=Depends(get_db), user=Depends(get_current_active_user)):
    return _call(db, workflow.request_status, request_id, user)


@router.get("/qc-rounds/{unit_id}/work")
def qc_round_work(unit_id: int, db=Depends(get_db), user=Depends(get_current_active_user)):
    return _call(db, workflow.round_context, unit_id, user)


@router.post("/resolutions/{resolution_id}/source-scope")
def opinion_source_scope(resolution_id: int, req: OpinionScopeRequest,
                         db=Depends(get_db), user=Depends(get_current_active_user)):
    from .resolution_scope import set_scope
    result = _call(db, set_scope, resolution_id, req, user)
    db.commit()
    return result


@router.post("/qc-rounds/{unit_id}/confirm")
def confirm_round(unit_id: int, req: RoundRequest, background_tasks: BackgroundTasks,
                  db=Depends(get_db), user=Depends(get_current_active_user)):
    result = _call(db, workflow.confirm_round, unit_id, req, user)
    db.commit()
    ids = result.get("card_message_ids", [])
    if ids:
        from purchase_warehouse.qc.router import _retire_review_cards
        from purchase_warehouse.qc import cards
        card = cards.notice_card("本轮质检已转异常处理",
            ["仓库已核对本轮全部实物，原退货／报废意见覆盖整轮。", "实际办理仍在原异常单跟进。"], template="grey")
        background_tasks.add_task(_retire_review_cards, unit_id, ids, card)
    return result


@router.post("/qc-rounds/{unit_id}/restore")
def restore_round(unit_id: int, req: RoundRequest, db=Depends(get_db), user=Depends(get_current_active_user)):
    result = _call(db, workflow.restore_round, unit_id, req, user)
    db.commit()
    return result


@router.get("/{exception_id}/qc-work")
def exception_work(exception_id: int, db=Depends(get_db), user=Depends(get_current_active_user)):
    return _call(db, workflow.exception_context, exception_id, user)


@router.post("/{exception_id}/qc-scope")
def scope(exception_id: int, req: ScopeRequest, db=Depends(get_db), user=Depends(get_current_active_user)):
    result = _call(db, workflow.set_scope, exception_id, req, user)
    db.commit()
    return result
