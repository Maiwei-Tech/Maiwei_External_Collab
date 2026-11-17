"""Explicit, tester-only workflow; never registers scheduler or outbound sends."""
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from portal.menu_access import require_any_menu, require_amz_access
from mwkj2_api import inventory_router as inv
from mwkj2_api.puhuo_supply_alerts import load_rows
from . import supply_trial as service
from .purchase_action_models import PurchaseAction

router = APIRouter(prefix="/api/puhuo-supply-trial", tags=["铺货补货试运行"],
                   dependencies=[Depends(require_amz_access)])
permission = require_any_menu("amz_merchandising", "amz")


class Scope(BaseModel):
    operator: str = Field(min_length=1, max_length=80)
    shop: str = Field(default="all", max_length=100)


class Confirmation(BaseModel):
    supply_checked: Literal[True]
    season_checked: bool = False


class Receipt(BaseModel):
    quantity: StrictInt = Field(gt=0, le=1000000)
    warehouse_date: date
    fba_date: date | None = None


def resolved(user, db, conn, operator):
    service.require_tester(user.id)
    sids = inv._resolve_sid_filter(user, db, conn)
    operators = inv._resolve_restock_operator_scope(user, db)
    if operator in ("all", "数字化", "eMAG") or not operator.strip():
        raise HTTPException(422, "请先选择具体铺货运营")
    if sids == [] or (operators is not None and operator not in operators):
        raise HTTPException(403, "无权查看该运营或店铺")
    return sids, operators


def current_rows(scope, user, db):
    with inv.connect_with_retry(inv._get_engine()) as conn:
        sids, operators = resolved(user, db, conn, scope.operator)
        return load_rows(conn, inv, sid_filter=sids, operators=operators,
                         operator=scope.operator, shop=scope.shop, today=datetime.now(inv.CN_TZ).date())["rows"]


def check_action_scope(action, user, db):
    row = action.payload["row"]
    with inv.connect_with_retry(inv._get_engine()) as conn:
        sids, operators = resolved(user, db, conn, row["operator"])
        if sids is not None and str(action.identity["sid"]) not in {str(s) for s in sids}:
            raise HTTPException(403, "该店铺权限已变化")


@router.get("/config")
def trial_config(user: User = Depends(permission), db: Session = Depends(get_db)):
    from auth.utils import is_admin
    from portal.router import get_user_visible_menu_keys
    from restock_board.supply_access import pilot_sids
    tracking_enabled = is_admin(user) or (
        bool(pilot_sids()) and "restock_tracking" in get_user_visible_menu_keys(user, db))
    return {"enabled": service.enabled(user.id), "testOnly": True, "externalWrites": False,
            "recipient": (user.full_name or user.username) if service.enabled(user.id) else None,
            "trackingEnabled": tracking_enabled}


@router.post("/generate")
def generate(body: Scope, user: User = Depends(permission), db: Session = Depends(get_db)):
    service.require_tester(user.id)
    rows = current_rows(body, user, db)
    try:
        return service.generate(db, user.id, rows)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, "测试补货单存储不可用；未创建采购单") from exc


@router.get("/orders")
def orders(operator: str, shop: str = "all", page: int = Query(1, ge=1),
           size: int = Query(20, ge=1, le=50), user: User = Depends(permission), db: Session = Depends(get_db)):
    with inv.connect_with_retry(inv._get_engine()) as conn:
        sids, _ = resolved(user, db, conn, operator)
    records = db.query(PurchaseAction).filter_by(owner_id=user.id, kind=service.KIND).order_by(
        PurchaseAction.created_at.desc(), PurchaseAction.id).limit(1001).all()
    if len(records) > 1000:
        raise HTTPException(503, "测试记录超过1000条，需归档后继续；未截断展示")
    records = [r for r in records if r.payload["row"]["operator"] == operator
        and (shop == "all" or r.payload["row"]["shop"] == shop)
        and (sids is None or str(r.identity["sid"]) in {str(s) for s in sids})]
    return {"rows": [service.serialize(r) for r in records[(page-1)*size:page*size]],
            "total": len(records), "page": page, "testOnly": True, "externalWrites": False}


@router.post("/{action_id}/confirm")
def confirm(action_id: str, body: Confirmation, user: User = Depends(permission), db: Session = Depends(get_db)):
    action = service.owned(db, user.id, action_id)
    check_action_scope(action, user, db)
    row = action.payload["row"]
    if row.get("costumePriority") and not body.season_checked:
        raise HTTPException(422, "装扮季节品需确认到仓可售时间与销售窗口")
    rows = current_rows(Scope(operator=row["operator"], shop=row["shop"]), user, db)
    fresh = next((r for r in rows if service.identity(r) == action.identity and r["kind"] == row["kind"]), None)
    return service.confirm(db, user.id, action_id, fresh)


@router.post("/{action_id}/receipt")
def receipt(action_id: str, body: Receipt, user: User = Depends(permission), db: Session = Depends(get_db)):
    action = service.owned(db, user.id, action_id)
    check_action_scope(action, user, db)
    return service.receipt(db, user.id, action_id, body.quantity, body.warehouse_date, body.fba_date)
