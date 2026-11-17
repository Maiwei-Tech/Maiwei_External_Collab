"""See the collaboration README for environment and data scope."""
from datetime import date, datetime, time, timedelta
from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_menu

from . import service
from .schemas import (
    LookupRequest,
    LookupResponse,
    PackageRegisterRequest,
    PackageRegisterResponse,
    ParentRelationRequest,
    PrecheckResponse,
    StagingLocationIn,
    StagingLocationOut,
)

router = APIRouter(
    prefix="/api/purchase-warehouse/receiving",
    tags=["云仓收货"],
    dependencies=[Depends(require_menu("warehouse"))],
)


@router.get("/staging-locations", response_model=List[StagingLocationOut])
def list_staging_locations(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """暂存位名录。H5 确认页的下拉、后台管理弹层都读这一个。"""
    return service.list_staging_locations(db)


@router.post("/staging-locations", response_model=StagingLocationOut)
def create_staging_location(
    req: StagingLocationIn,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    try:
        out = service.create_staging_location(db, req.name)
        db.commit()
        return out
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/staging-locations/{location_id}", response_model=StagingLocationOut)
def update_staging_location(
    location_id: int,
    req: StagingLocationIn,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """改名只影响以后新登记的记录 —— 已收包裹上的是名字快照,不跟着变。"""
    try:
        out = service.update_staging_location(db, location_id, req.name)
        db.commit()
        return out
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/staging-locations/{location_id}")
def delete_staging_location(
    location_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """从「以后能选的」名单里拿掉,历史记录照旧显示原来的名字。"""
    try:
        out = service.delete_staging_location(db, location_id)
        db.commit()
        return {"ok": True, **out}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/precheck", response_model=PrecheckResponse)
def precheck(
    req: LookupRequest,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """第一步判重:只查本地登记表的 logistics_no 唯一索引,毫秒级,不碰采购库。

    采购单匹配走 /lookup —— 那个要跨库,前端在拍第二张照片时异步发。
    """
    try:
        return service.precheck_package(db, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/lookup", response_model=LookupResponse)
def lookup(
    req: LookupRequest,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """确认页查询:定单号 + 查采购单 + 判重。只读,不写任何库。"""
    try:
        return service.lookup_package(db, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"查询失败: {exc}")


def _filters(
    range: Optional[str] = Query(None, pattern="^(today|yesterday|last7)$"),
    date_from: Optional[date] = Query(None, description="起始日(含)"),
    date_to: Optional[date] = Query(None, description="结束日(含)"),
    company: Optional[str] = Query(None),
    match_status: Optional[str] = Query(None, pattern="^(matched|unmatched|pending)$"),
    arrival_status: Optional[str] = Query(None, pattern="^(normal|partial|damaged)$"),
    staging_location: Optional[str] = Query(None),
    received_by_name: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None, description="快递单号 / 采购单号 模糊匹配"),
) -> dict:
    """列表与导出共用的筛选参数。

    date_to 对用户是**含当天**的,内部转成开区间(+1 天)—— 否则选「到 8-12」会
    漏掉 8-12 当天的记录,这是最容易被投诉的那种边界错。
    """
    return {
        "range_key": range,
        "date_from": datetime.combine(date_from, time.min) if date_from else None,
        "date_to": datetime.combine(date_to, time.min) + timedelta(days=1) if date_to else None,
        "company": company,
        "match_status": match_status,
        "arrival_status": arrival_status,
        "staging_location": staging_location,
        "received_by_name": received_by_name,
        "keyword": keyword,
    }


@router.get("/packages")
def list_packages(
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    f: dict = Depends(_filters),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """已收包裹列表,最新在前。H5 页用 range 快捷范围,桌面页用 date_from/date_to。"""
    try:
        return service.list_packages(db, offset=offset, limit=limit, **f)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/export")
def export_packages(
    f: dict = Depends(_filters),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """按当前筛选导出 xlsx。与列表共用筛选,保证导出的就是看到的。"""
    try:
        content = service.export_packages_xlsx(db, **f)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    filename = f"收货记录_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/packages", response_model=PackageRegisterResponse)
def register_package(
    req: PackageRegisterRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """确认登记。缺单号/未选暂存位 → 400;写库失败 → 500。"""
    try:
        result = service.register_package(db, req, user)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"包裹登记失败: {exc}")
    return result


@router.post("/packages/{package_id}/parent-waybill", response_model=PackageRegisterResponse)
def confirm_parent_waybill(
    package_id: int,
    req: ParentRelationRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    from auth.utils import is_admin
    from portal.router import get_user_visible_menu_keys

    can_manage = is_admin(user) or 'warehouse_admin' in get_user_visible_menu_keys(user, db)
    try:
        result = service.confirm_parent_relation(db, package_id, req, user, can_manage=can_manage)
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    return result

