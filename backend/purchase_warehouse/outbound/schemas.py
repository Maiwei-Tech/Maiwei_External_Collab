"""出库请求 / 响应模型。

⚠️ 挂了 `response_model` 的端点,service 层新增的字段必须同步加进这里,否则
   FastAPI 会**静默丢掉**它(约定 §五①,inbound / qc 的 schemas 有同款警告)。
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class OutboundSubmitRequest(BaseModel):
    """一次出库提交(SKU 级)= 从一个货架上拿走一个数量。

    `unit_id` 是扫 10×10 面单条码扫出来的**质检单元** id(warehouse_qc_units.id),
    与入库扫的是同一张纸 —— 货上贴的还是它。
    ⚠️ 条码扫出来**可能带前导 0**(qc/barcode.py:54),前端要 `int()` 转过再传。

    一个 SKU 从两个架子各拿一些 → **提交两次**,每次是独立的一笔。
    """

    unit_id: int = Field(gt=0)
    
    shelf_code: str = Field(min_length=1, max_length=64)
    
    quantity: int = Field(gt=0)


class OutboundStockOut(BaseModel):
    """扫完面单之后回给现场的**可出数量**,让人在填数之前就知道架上还剩多少。

    🔴 `shelves` 是**按货架分**的余量,不是一个总数:货可能分放在几个架子上,
       只给总数的话现场不知道该去哪个架子拿、那个架子够不够。
    """

    unit_id: int
    sku: Optional[str] = None
    product_name: Optional[str] = None
    kind: Optional[str] = None
    board_no: Optional[str] = None
    
    inbound_qty: int = 0
    outbound_qty: int = 0
    available_qty: int = 0
    
    shelves: list = Field(default_factory=list)


class StockLocationOut(BaseModel):
    """库位查询的一行 = **一个 SKU 在一个货架上**还剩多少。

    跨质检单元汇总(同一个 SKU 分批到货会有好几个单元),所以 `units` 是
    「这一格由几个单元凑出来的」、`board_nos` 是那几个单元各自的板号。
    """

    sku: Optional[str] = None
    shelf_code: Optional[str] = None
    
    shelf_name: Optional[str] = None
    
    quantity: int = 0
    
    units: int = 0
    board_nos: list = Field(default_factory=list)


class OutboundRecordOut(BaseModel):
    """一条出库记录(提交与列表**共用同一份出参**)。"""

    id: int
    
    unit_id: Optional[int] = None
    sku: Optional[str] = None
    
    product_name: Optional[str] = None
    
    kind: Optional[str] = None
    order_sn: Optional[str] = None
    board_no: Optional[str] = None
    
    shelf_code: Optional[str] = None
    
    
    shelf_name: Optional[str] = None
    quantity: int
    operator_name: Optional[str] = None
    created_at: Optional[str] = None
