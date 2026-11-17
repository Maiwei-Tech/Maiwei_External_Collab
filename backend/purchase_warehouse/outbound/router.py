"""See the collaboration README for environment and data scope."""
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_menu
from purchase_warehouse.inbound.service import InboundError

from . import service
from .schemas import (
    OutboundRecordOut,
    OutboundStockOut,
    OutboundSubmitRequest,
    StockLocationOut,
)

router = APIRouter(
    prefix="/api/purchase-warehouse/outbound",
    tags=["云仓出库"],
    dependencies=[Depends(require_menu("warehouse_inbound"))],
)


@contextmanager
def _guard(db: Session, action: str):
    """400 与 500 的分流闸。每个会写库的端点都包一层。

    🔴 **只放行 `OutboundError` 的中文原文。** 裸 `ValueError` 走 500 固定文案 +
       原文只进服务端日志 —— `ValueError` 是 Python 里最常见的异常(日期解析、
       `int()` 转换、第三方库校验都抛它),写成 `except ValueError` 就原样回,
       哪天某个库在里面抛一句英文,那串技术信息会直接显示在**现场出库员的手机屏**上。
       口径与 inbound/router.py 一致。
    """
    try:
        yield
    except (service.OutboundError, InboundError) as exc:
        
        
        
        
        
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        print(f"[pw-outbound] {action}失败: {exc}")
        raise HTTPException(status_code=500, detail=f"{action}失败,请重试")


@router.get("/stock/{unit_id}", response_model=OutboundStockOut)
def unit_stock(
    unit_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """扫完面单先看这个:这件货入了多少、出了多少、**每个架子还剩多少**。

    现场靠它决定去哪个架子拿、能拿多少 —— 所以余量是**按货架分开给**的,
    不是一个总数(同一个 SKU 可能分放在好几个架子上)。
    """
    with _guard(db, "查库存"):
        return service.unit_stock(db, unit_id)


@router.get("/locations", response_model=List[StockLocationOut])
def stock_locations(
    sku: str = Query(..., min_length=1, max_length=255, description="SKU 模糊匹配"),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """库位查询:这个 SKU 现在放在**哪些货架**上、各剩多少。

    一行 = 一个 SKU × 一个货架。同一个 SKU 分批到货(多个质检单元)会被汇总进
    同一行,`units` 说明它是几批凑出来的、`board_nos` 是那几批的板号。

    🔴 **只列还有货的**。出空的架子留着只会让人跑空趟;历史去出库记录里看。
    """
    with _guard(db, "库位查询"):
        return service.stock_by_sku(db, sku, limit=limit)


@router.post("/records", response_model=OutboundRecordOut)
def submit_outbound(
    req: OutboundSubmitRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    with _guard(db, "出库提交"):
        
        return service.submit_outbound(
            db, req.unit_id, req.shelf_code, req.quantity, user
        )


@router.get("/records", response_model=List[OutboundRecordOut])
def list_records(
    sku: Optional[str] = Query(None, max_length=255, description="**精确**匹配,现场扫出来的整串"),
    keyword: Optional[str] = Query(None, max_length=255, description="SKU / 采购单号 模糊匹配"),
    operator: Optional[str] = Query(None, max_length=64, description="操作人姓名 模糊匹配"),
    date_from: Optional[date] = Query(None, description="起始日(含)"),
    date_to: Optional[date] = Query(None, description="结束日(含)"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """出库记录列表,最新的在前。每行自带 `shelf_code`(从哪个架子拿的)。

    筛选口径全在 service.list_records,本层只做**日期的闭/开区间换算**:
    `date_to` 对用户是**含当天**的,转成开区间要 +1 天(同 inbound / receiving)——
    否则选「到 8-27」会漏掉 8-27 当天的记录,这是最容易被投诉的那种边界错。
    """
    return service.list_records(
        db,
        sku=sku,
        keyword=keyword,
        operator=operator,
        date_from=datetime.combine(date_from, time.min) if date_from else None,
        date_to=(
            datetime.combine(date_to, time.min) + timedelta(days=1) if date_to else None
        ),
        offset=offset,
        limit=limit,
    )
