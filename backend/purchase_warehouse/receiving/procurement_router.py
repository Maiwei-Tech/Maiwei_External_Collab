"""补关联与无运单收货独立门禁，不放宽既有收货 API。"""
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_any_menu

from . import erp_source, procurement_links
from .models import WarehousePackage


class SelectedPurchaseItem(BaseModel):
    order_sn: str = Field(min_length=1, max_length=80)
    item_id: int = Field(gt=0, strict=True)


class PurchaseLinkRequest(BaseModel):
    selected_items: List[SelectedPurchaseItem] = Field(min_length=1, max_length=100)
    expected_revision: Optional[str] = Field(default=None, max_length=64)


class PurchaseReconciliationRequest(BaseModel):
    request_id: UUID
    selected_items: List[SelectedPurchaseItem] = Field(default_factory=list, max_length=100)
    expected_revision: Optional[str] = Field(default=None, max_length=64)


class RegistrationCorrectionRequest(BaseModel):
    request_id: UUID
    action: Literal["waybill", "remove_waybill", "cancel", "restore"]
    logistics_no: Optional[str] = Field(default=None, min_length=1, max_length=128)
    expected_revision: Optional[str] = Field(default=None, max_length=64)


class InternalRegisterRequest(BaseModel):
    request_id: str = Field(pattern=r"^[a-fA-F0-9]{14}$")
    selected_items: List[SelectedPurchaseItem] = Field(default_factory=list, max_length=100)
    staging_location: str = Field(min_length=1, max_length=64)
    package_photo_url: str = Field(min_length=1, max_length=1024)
    label_photo_url: Optional[str] = Field(default=None, max_length=1024)
    arrival_status: Literal["normal", "partial", "damaged"] = "normal"
    company: Optional[str] = None
    remark: Optional[str] = None


router = APIRouter(
    prefix="/api/purchase-warehouse/receiving", tags=["云仓采购关联"],
    dependencies=[Depends(require_any_menu("warehouse", "warehouse_qc"))],
)


def _permissions(db, user):
    from portal.router import get_user_visible_menu_keys
    if is_admin(user):
        return {"can_manage": True, "can_qc": True}
    keys = get_user_visible_menu_keys(user, db)
    return {"can_manage": "warehouse_admin" in keys, "can_qc": "warehouse_qc" in keys}


def _error(db, exc):
    db.rollback()
    code = (409 if isinstance(exc, procurement_links.ProcurementCorrectionConflict) else
            403 if isinstance(exc, PermissionError) else 404 if isinstance(exc, LookupError) else 400)
    raise HTTPException(status_code=code, detail=str(exc)) from exc


@router.get("/purchase-candidates")
def purchase_candidates(q: str = Query(min_length=2, max_length=100),
                        _user: User = Depends(get_current_active_user)):
    try:
        return erp_source.search_purchase_candidates(q)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "采购资料暂时无法读取，请稍后重试") from exc


@router.post("/packages/{package_id}/purchase-link")
def purchase_link(package_id: int, req: PurchaseLinkRequest,
                  db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    try:
        value = procurement_links.link_purchase(db, package_id, req, user, **_permissions(db, user))
        db.commit()
        return value
    except (ValueError, LookupError, PermissionError) as exc:
        _error(db, exc)


@router.get("/packages/{package_id}/purchase-link")
def purchase_link_context(package_id: int, db: Session = Depends(get_db),
                           user: User = Depends(get_current_active_user)):
    try:
        return procurement_links.context(db, package_id, user, **_permissions(db, user))
    except (ValueError, LookupError, PermissionError) as exc:
        _error(db, exc)


@router.post("/packages/{package_id}/purchase-reconciliation")
def purchase_reconciliation(package_id: int, req: PurchaseReconciliationRequest,
                  db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    try:
        value = procurement_links.reconcile_purchase(db, package_id, req, user, **_permissions(db, user))
        db.commit()
        return value
    except (ValueError, LookupError, PermissionError) as exc:
        _error(db, exc)


@router.get("/packages/{package_id}/purchase-reconciliation/{request_id}")
def purchase_reconciliation_status(package_id: int, request_id: UUID,
                  db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    try:
        return procurement_links.correction_status(db, package_id, request_id, user,
                                                   **_permissions(db, user))
    except (ValueError, LookupError, PermissionError) as exc:
        _error(db, exc)


@router.post("/packages/{package_id}/registration-correction")
def registration_correction(package_id: int, req: RegistrationCorrectionRequest,
                  db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    try:
        value = procurement_links.correct_registration(db, package_id, req, user, **_permissions(db, user))
        db.commit()
        return value
    except (ValueError, LookupError, PermissionError) as exc:
        _error(db, exc)


@router.post("/packages/internal")
def register_internal(req: InternalRegisterRequest, db: Session = Depends(get_db),
                      user: User = Depends(get_current_active_user)):
    try:
        permissions = _permissions(db, user)
        value = procurement_links.register_internal(db, req, user, can_manage=permissions["can_manage"])
        db.commit()
        return value
    except (ValueError, LookupError, PermissionError) as exc:
        _error(db, exc)


@router.get("/packages/internal/{request_id}")
def internal_status(request_id: str, db: Session = Depends(get_db),
                    user: User = Depends(get_current_active_user)):
    try:
        return procurement_links.get_internal(db, request_id, user,
                     can_manage=_permissions(db, user)["can_manage"])
    except (ValueError, LookupError, PermissionError) as exc:
        _error(db, exc)


@router.get("/packages/{package_id}/internal-label")
def internal_label(package_id: int, db: Session = Depends(get_db),
                   user: User = Depends(get_current_active_user)):
    try:
        package = db.get(WarehousePackage, package_id)
        if package is None:
            raise LookupError("包裹不存在")
        if package.no_source != "internal":
            raise ValueError("本箱有实际运单，不需要内部箱号标签")
        procurement_links._assert_actor(package, user, **_permissions(db, user))
        return {"package_id": package.id, "logistics_no": package.logistics_no,
                "received_at": package.received_at.isoformat(),
                "staging_location": package.staging_location}
    except (ValueError, LookupError, PermissionError) as exc:
        _error(db, exc)
