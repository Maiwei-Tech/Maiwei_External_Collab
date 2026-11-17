"""入库请求 / 响应模型。

⚠️ 加工单只有**只读列表**的出参(ProcessOrderOut);建单的入参归 I5,由对应任务追加。

⚠️ 挂了 `response_model` 的端点,service 层新增的字段必须同步加进这里,否则
   FastAPI 会**静默丢掉**它(约定 §五①,qc/schemas.py 有同款警告)。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class ReconcileRow(BaseModel):
    """数量核对的一行 = 一个质检单元。四个数放一起对(交接单 §5)。

    🔴 三处 `None` 与 `0` **语义完全不同**,前端不许折成 0:
      · `plan_sets` = None —— 业务库拿不到 / 那张表当晚还没重灌(T+1)
      · `expected_sets` = None —— 有子件还没点数,套数算不出来
      · `diff` = None —— 同上,没有应收就谈不上差额
    """

    unit_id: Optional[int] = None
    sku: Optional[str] = None
    kind: Optional[str] = None
    ptp_sn: Optional[str] = None
    board_no: Optional[str] = None

    
    plan_sets: Optional[int] = None
    
    plan_sync_time: Optional[str] = None

    
    expected_sets: Optional[int] = None

    
    gone_qty: int = 0
    pending_qty: int = 0

    
    inbound_sets: int = 0
    bad_num: int = 0
    
    times: int = 0
    last_at: Optional[str] = None

    
    diff: Optional[int] = None


class ShelfIn(BaseModel):
    """新增 / 改名的入参 —— 只给**别名**。

    条形码由系统生成(纯数字、唯一、永不改),不接受外部指定:它的全部意义就是
    「系统发的、别人别管」,让人能指定就会有人开始手编码。
    """

    name: str = Field(min_length=1, max_length=64)


class ShelfOut(BaseModel):
    id: int
    
    code: str
    
    name: str


class InboundSubmitRequest(BaseModel):
    """See the collaboration README for environment and data scope."""

    unit_id: int = Field(gt=0)
    
    shelf_code: str = Field(min_length=1, max_length=64)
    
    good_num: int = Field(ge=0)
    
    bad_num: int = Field(default=0, ge=0)

    
    
    
    
    
    force: bool = False
    force_reason: Optional[str] = Field(default=None, max_length=64)


class InboundRecordOut(BaseModel):
    """一条入库记录(提交 / 重推 / 列表**共用同一份出参**)。

    `lingxing_order_sn` 为空 = 还没报成,可重试。
    """

    id: int
    
    unit_id: Optional[int] = None
    
    sku: Optional[str] = None
    
    product_name: Optional[str] = None
    
    
    kind: Optional[str] = None
    
    ptp_sn: Optional[str] = None
    
    
    
    combo: Optional[Dict[str, Any]] = None
    
    order_sn: Optional[str] = None
    good_num: int
    bad_num: int
    
    force_reason: Optional[str] = None
    
    
    wid: Optional[int] = None
    supplier_id: Optional[int] = None
    
    shelf_code: Optional[str] = None
    
    
    shelf_name: Optional[str] = None
    
    idempotent_code: Optional[str] = None
    lingxing_order_sn: Optional[str] = None
    
    
    lingxing: Optional[Dict[str, Any]] = None
    operator_name: Optional[str] = None
    created_at: Optional[str] = None


class ProcessOrderOut(BaseModel):
    """一笔组合品入库的人工加工待办；历史未关联入库的条目保留空关联。

    列表及人工确认回执共用，不代表领星结果已经过接口核验。
    """

    id: int
    inbound_record_id: Optional[int] = None
    ptp_no: Optional[str] = None
    
    lingxing_process_sn: Optional[str] = None
    combo_sku: Optional[str] = None
    quantity_num: int
    status: str
    
    lingxing: Optional[Dict[str, Any]] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
