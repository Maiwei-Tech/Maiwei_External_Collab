"""AI 诊断端点:产品经营工作台详情页专用,只读分析,不向领星发送任何动作。"""

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from portal.menu_access import require_any_menu

from ops_ai import service

router = APIRouter(prefix="/api/ops-ai", tags=["ops-ai"])


def _check_scope(current_user: User, db: Session, sid: str) -> None:
    """店铺 ACL:与产品详情端点同一收窄(sid scope);越权在取数前拦住。"""
    from mwkj2_api.inventory_router import _get_engine, _resolve_sid_filter

    with _get_engine().connect() as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
    if sid_filter is not None and str(sid) not in [str(s) for s in sid_filter]:
        raise HTTPException(status_code=403, detail="无权访问该店铺")


def _clean_identity(sid: str, asin: str, seller_sku: str) -> tuple:
    sid, asin, sku = str(sid or "").strip(), str(asin or "").strip(), str(seller_sku or "").strip()
    if not (sid and asin and sku):
        raise HTTPException(status_code=400, detail="缺少 SID、ASIN 或 Seller SKU")
    return sid, asin, sku


@router.post("/diagnose")
def start_diagnose(
    body: dict = Body(default_factory=dict),
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    sid, asin, sku = _clean_identity(
        body.get("sid"), body.get("asin"), body.get("sellerSku")
    )
    _check_scope(current_user, db, sid)
    try:
        return service.start_diagnosis(
            sid, asin, sku,
            created_by=current_user.full_name or current_user.username or "",
            refresh=bool(body.get("refresh")),
        )
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="AI 诊断服务暂不可用") from exc


@router.get("/diagnose")
def get_diagnose(
    sid: str,
    asin: str,
    sellerSku: str,
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    sid, asin, sku = _clean_identity(sid, asin, sellerSku)
    _check_scope(current_user, db, sid)
    try:
        return service.diagnosis_status(sid, asin, sku)
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="AI 诊断服务暂不可用") from exc
