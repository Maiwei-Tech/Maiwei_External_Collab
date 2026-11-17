"""打包难度(产品评级)的批量导入导出 API。模块背景见 `__init__.py`。

挂在**云仓管理**菜单(`warehouse_admin`)下 —— 补录评级是主管的活,
不是现场作业,所以不给收货/质检/入库那几个现场 key。
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_menu

from . import service

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/purchase-warehouse/pack-grades",
    tags=["云仓打包难度"],
    dependencies=[Depends(require_menu("warehouse_admin"))],
)



MAX_UPLOAD = 10 * 1024 * 1024


@router.get("/template.xlsx")
def export_template(
    days: int = Query(90, ge=1, le=3650, description="取近多少天发过的 SKU"),
    limit: int = Query(20000, ge=1, le=50000),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """导出待填表:**出库在发的 SKU** + 已有评级(有就带出来,没有留空)。

    🔴 导的不是「已有评级的那几行」—— 那只有个位数,拿到手没法用。要的是
       「该填哪些」,所以清单来自出库实际发过的货,并**按发货次数倒序**:
       填了前 200 个就覆盖掉大部分出货量,统计立刻就有分类了。
    """
    try:
        blob = service.build_template_xlsx(db, days=days, limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pack-grades] 导出模板失败")
        raise HTTPException(status_code=500, detail=f"导出失败: {exc}")
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="pack-grades.xlsx"'},
    )


@router.post("/import")
async def import_grades(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    blob = await file.read()
    if not blob:
        raise HTTPException(status_code=400, detail="文件是空的")
    if len(blob) > MAX_UPLOAD:
        raise HTTPException(status_code=400, detail="文件太大(超过 10MB)")
    try:
        return service.import_xlsx(db, blob, user)
    except ValueError as exc:
        
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception("[pack-grades] 导入失败")
        raise HTTPException(status_code=500, detail=f"导入失败: {exc}")


@router.get("")
def list_grades(
    keyword: Optional[str] = Query(None, max_length=64),
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """已填过的评级 —— 导入完看一眼对不对。"""
    return service.list_grades(db, keyword=keyword, limit=limit)
