"""采购仓库流程 —— 请求/响应模型(Pydantic v2)。

第 1 期骨架:先定义收货 / 质检 / 异常 / 组装 / 入库 / 货架绑定的请求结构(方案 §8.2 任务7),
具体端点实现见后续 §8.3~§8.9。字段命名对齐 flow_nodes / sku_shelves 列。
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class Attachment(BaseModel):
    """附件(图片等)URL + 元数据;数据库只存 URL,不存二进制。"""

    url: str
    name: Optional[str] = None
    size: Optional[int] = None
    kind: Optional[str] = None  


class SourceItem(BaseModel):
    """一条采购子项源快照(来自 caigoudan,写入 flow_nodes 时的源字段)。"""

    source_row_id: int
    order_sn: Optional[str] = None
    custom_order_sn: Optional[str] = None
    purchase_order_id: Optional[str] = None
    purchase_order_sn: Optional[str] = None
    item_id: Optional[int] = None
    product_id: Optional[int] = None
    product_name: Optional[str] = None
    sku: Optional[str] = None
    fnsku: Optional[str] = None
    msku: Optional[str] = None
    supplier_id: Optional[int] = None
    supplier_name: Optional[str] = None
    warehouse_id: Optional[int] = None
    warehouse_name: Optional[str] = None
    logistics_company: Optional[str] = None
    logistics_order_no: Optional[str] = None
    quantity_expected: Optional[int] = None



class ReceiveRegisterRequest(BaseModel):
    logistics_order_no: str
    logistics_company: Optional[str] = None
    remark: Optional[str] = None
    items: List[SourceItem] = Field(default_factory=list)
    quantities: Dict[int, int] = Field(default_factory=dict)  
    
    arrival_status: Optional[str] = None       
    arrival_status_text: Optional[str] = None
    received_package_count: Optional[int] = None  
    expected_package_count: Optional[int] = None  
    is_damaged: bool = False
    attachments: List[Attachment] = Field(default_factory=list)  



class QcSubmitRequest(BaseModel):
    receive_node_id: Optional[int] = None       
    source_row_id: int                          
    item_id: Optional[int] = None               
    node_status: str = Field(pattern="^(done|exception)$")
    quantity_actual: Optional[int] = None      
    
    length_cm: Optional[float] = None
    width_cm: Optional[float] = None
    height_cm: Optional[float] = None
    weight_g: Optional[float] = None
    remark: Optional[str] = None
    
    exception_type: Optional[str] = None
    quantity_exception: Optional[int] = None
    exception_detail: Optional[str] = None
    attachments: List[Attachment] = Field(default_factory=list)
    reuse_history: bool = False                  



class ExceptionUpdateRequest(BaseModel):
    resolution_status: Optional[str] = None    
    priority: Optional[str] = None             
    next_action: Optional[str] = None
    owner_name: Optional[str] = None
    remark: Optional[str] = None               
    add_attachments: List[Attachment] = Field(default_factory=list)  


class ExceptionReviewRequest(BaseModel):
    """异常「申请关闭」复核(仅管理员):approve→已关闭(只读、不移列表);reject→回退 prev_status + 记录原因。"""

    action: Literal["approve", "reject"]
    reason: Optional[str] = None               



class AssemblySubmitRequest(BaseModel):
    source_row_id: int
    quantity_actual: Optional[int] = None      
    remark: Optional[str] = None               
    package_remark: Optional[str] = None       
    is_exception: bool = False
    exception_type: Optional[str] = None
    exception_detail: Optional[str] = None
    attachments: List[Attachment] = Field(default_factory=list)



class StockInSubmitRequest(BaseModel):
    source_row_id: int
    sku: str
    quantity_actual: Optional[int] = None
    shelf_code: str
    remark: Optional[str] = None


class ShelfBindRequest(BaseModel):
    sku: str
    shelf_code: str
    warehouse_id: Optional[int] = None
    warehouse_name: Optional[str] = None
    shelf_label: Optional[str] = None
    is_primary: bool = False
    capacity_quantity: Optional[int] = None
    remark: Optional[str] = None



class FlowNodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_row_id: Optional[int] = None
    order_sn: Optional[str] = None
    purchase_order_sn: Optional[str] = None
    sku: Optional[str] = None
    product_name: Optional[str] = None
    supplier_name: Optional[str] = None
    warehouse_name: Optional[str] = None
    logistics_order_no: Optional[str] = None
    node_code: str
    node_name: str
    node_status: str
    attempt_no: int
    is_current: bool
    quantity_expected: Optional[int] = None
    quantity_actual: Optional[int] = None
    quantity_exception: int
    shelf_code: Optional[str] = None
    exception_type: Optional[str] = None
    exception_detail: Optional[str] = None
    remark: Optional[str] = None
    handler_name: Optional[str] = None
