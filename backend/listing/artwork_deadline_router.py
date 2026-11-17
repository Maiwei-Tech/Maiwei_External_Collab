from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from auth.dependencies import require_admin
from auth.developer_grant import product_developer_scope_names
from auth.models import User
from auth.utils import is_admin
from database import get_db
from listing.db import get_db_engine
from listing.services import artwork_deadline as service
from ops_opening.models import ArtworkDeadlinePolicy
from portal.menu_access import require_menu

router = APIRouter(prefix="/api/listing/artwork-deadlines", tags=["作图确认期限"])
menu = require_menu("listing")


def policy_db(db: Session = Depends(get_db)):
    try:
        db.query(ArtworkDeadlinePolicy).limit(0).all()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "作图期限规则尚未完成数据库迁移，请联系管理员") from None
    return db


@router.get("")
def list_deadlines(state: Literal["pending", "history", "transferred"] = "pending",
                   page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200),
                   skus: str | None = Query(None, max_length=32000),
                   db: Session = Depends(policy_db), user: User = Depends(menu)):
    policy = db.get(ArtworkDeadlinePolicy, 1)
    scope = None if is_admin(user) else product_developer_scope_names(user, db)
    sku_list = list(dict.fromkeys(x.strip() for x in skus.split(",") if x.strip())) if skus else None
    if sku_list is not None and len(sku_list) > 200:
        raise HTTPException(422, "单次最多查询 200 个 SKU")
    try:
        result = service.load_page(get_db_engine(), scope=scope, state=state, page=page, size=size,
                                   activated_at=policy.activated_at if policy else None, skus=sku_list)
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {**result, "can_manage": is_admin(user), "activated_at": service.iso(policy.activated_at) if policy else None,
            "receiver": service.RECEIVER, "days": service.DEADLINE_DAYS}


@router.post("/activate")
def activate(db: Session = Depends(policy_db), user: User = Depends(require_admin)):
    policy = db.get(ArtworkDeadlinePolicy, 1)
    if policy is None:
        try:
            target = service.receiver(db)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        policy = ArtworkDeadlinePolicy(id=1, activated_at=service.now(), activated_by=user.id, receiver_id=target.id)
        db.add(policy)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            policy = db.get(ArtworkDeadlinePolicy, 1)
            if policy is None:
                raise
    return {"activated_at": service.iso(policy.activated_at)}


class HistoricalItem(BaseModel):
    sku: str = Field(min_length=1, max_length=160)
    snapshot: str = Field(min_length=64, max_length=64)


class HistoricalInput(BaseModel):
    items: list[HistoricalItem] = Field(min_length=1, max_length=50)


@router.post("/confirm-history")
def confirm_history(body: HistoricalInput, db: Session = Depends(policy_db), user: User = Depends(require_admin)):
    policy = db.get(ArtworkDeadlinePolicy, 1)
    if policy is None:
        raise HTTPException(409, "请先启用规则，固定历史逾期分界时间")
    try:
        target = service.receiver(db, policy)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    owners = service.owner_ids(db)
    results = []
    for item in body.items:
        try:
            results.append(service.transfer_one(get_db_engine(), sku=item.sku, expected_snapshot=item.snapshot,
                           activated_at=policy.activated_at, target_id=target.id, owners=owners,
                           actor_id=user.id, actor_name=user.full_name, historical=True))
        except ValueError as exc:
            results.append({"sku": item.sku, "status": "skipped", "reason": str(exc)})
    return {"items": results}
