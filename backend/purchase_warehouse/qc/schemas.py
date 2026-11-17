"""质检 API 的请求/响应模型。

⚠️ **挂了 `response_model` 的端点，service 层新增的字段必须同步加进这里**,
   否则 FastAPI 会**静默丢掉**它 —— 前端拿不到、也不报错(约定 §五①)。
   收货的 `/lookup` 就踩过一次(`resupply` 字段被吃掉)。
   所以现场上下文还会长的端点(如 `/precheck`)**故意不挂 response_model**。
"""
from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional, Union
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PrecheckRequest(BaseModel):
    """扫快递单。"""

    logistics_no: str = Field(..., max_length=128)


class SnapshotResponse(BaseModel):
    """拉采购明细落快照的结果。

    `source_unreachable=True` 表示**没查成**(源库不可达),不是「查过了这单没货」——
    两者必须分得开,前端文案也要分开(设计 §4.2)。
    """

    package_id: int
    created: int
    source_unreachable: bool
    lookup_key: Optional[str] = None
    items: List[Dict[str, Any]] = Field(default_factory=list)



class SamplePhoto(BaseModel):
    """See the collaboration README for environment and data scope."""

    url: str = Field(..., max_length=1024)
    kind: Literal["top", "dimension_lw", "dimension_h", "weight", "dimension"]


class KeptLingxingPhoto(BaseModel):
    """See the collaboration README for environment and data scope."""

    model_config = ConfigDict(extra="forbid")

    lx_file_id: int = Field(..., gt=0)

class PackMaterialItem(BaseModel):
    """一种包材 + 它的用量(v102)。

    `qty` 允许为空:有些包材论「用不用」不论「用几个」。**空就是空,不补 0** ——
    0 会被组装工读成「不用这个包材」,那是另一回事。
    """

    name: str = Field(..., max_length=255)
    category: Optional[str] = Field(None, max_length=64)
    qty: Optional[int] = Field(None, ge=0)


class QcSaveRequest(BaseModel):
    """质检录入。**全部可选** —— 现场是边做边存的,不是一次填完。

    现场无需强制点数；本次明细由开始处理动作带入，规格仍可边做边存。
    """

    quantity_actual: Optional[int] = Field(None, ge=0)
    
    
    scope_item_ids: Optional[List[Annotated[int, Field(gt=0, strict=True)]]] = Field(
        None, min_length=1, max_length=500)

    
    
    
    
    
    
    
    
    
    
    
    
    
    
    sample_photos: Optional[List[Union[str, SamplePhoto, KeptLingxingPhoto]]] = None
    package_material: Optional[str] = Field(None, max_length=128)
    package_material_qty: Optional[int] = Field(None, ge=0)
    package_method: Optional[str] = Field(None, max_length=128)
    package_spec: Optional[str] = Field(None, max_length=128)
    assembly_note: Optional[str] = None

    
    
    
    
    
    
    
    
    package_materials: Optional[List[PackMaterialItem]] = None
    special_packings: Optional[List[str]] = None
    special_cases: Optional[List[str]] = None

    
    length_cm: Optional[float] = Field(None, ge=0)
    width_cm: Optional[float] = Field(None, ge=0)
    height_cm: Optional[float] = Field(None, ge=0)
    weight_g: Optional[float] = Field(None, ge=0)

    grade: Optional[str] = Field(None, max_length=16)


class QcSpecEditRequest(BaseModel):
    """See the collaboration README for environment and data scope."""

    model_config = ConfigDict(extra="forbid")

    length_cm: Optional[float] = None
    width_cm: Optional[float] = None
    height_cm: Optional[float] = None
    weight_g: Optional[float] = None


class SetsRequest(BaseModel):
    """组合品按套数回填各子件件数。

    上限给到 10 万:一次采购不可能更多,但也不该在这里因为业务量长大而卡住。
    """

    sets: int = Field(ge=0, le=100000)


class BoardRequest(BaseModel):
    """周转板号 —— 建板 / 上板共用。"""

    board_no: str = Field(..., max_length=64)


class QcExceptionRequest(BaseModel):
    """See the collaboration README for environment and data scope."""

    kind: Literal["数量", "质量不良", "错货"]
    request_id: Optional[UUID] = None
    
    quantity_counted: Optional[int] = Field(None, ge=0)
    
    quantity_exception: Optional[int] = Field(None, gt=0)
    exception_detail: Optional[str] = None
    photos: List[str] = Field(default_factory=list)
    
    owner_user_id: int
    owner_role: Literal["ops", "purchase", "qc"] = "ops"
    owner_name: Optional[str] = Field(None, max_length=255)
    
    choice: Literal["继续", "挂起"] = "继续"


class QcTerminationScope(BaseModel):
    qc_item_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0)


class QcTerminateRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)
    qc_item_id: int = Field(..., gt=0)
    exception: Optional[QcExceptionRequest] = None
    scope: List[QcTerminationScope] = Field(..., min_length=1)
    draft: Optional[QcSaveRequest] = None


class QcReviewRequest(BaseModel):
    """See the collaboration README for environment and data scope."""

    approve: bool
    reason: Optional[str] = Field(None, max_length=1000)
    round: Optional[str] = Field(None, max_length=64)


class QcOfflineConfirmRequest(BaseModel):
    """See the collaboration README for environment and data scope."""

    offline_by: str = Field(..., min_length=1, max_length=120)
    note: Optional[str] = Field(None, max_length=255)


class QcUrgentRequest(BaseModel):
    """客户催办。原因选填 —— 现场常常只是「客户催了」,强制填反而会被乱填。"""

    reason: Optional[str] = Field(None, max_length=500)
    assignee_id: Optional[int] = Field(None, gt=0)
    request_id: Optional[UUID] = None


class PrintMarkRequest(BaseModel):
    """记 / 撤「打印过了」。

    🔴 由前端在点「确认打印」那一刻调,**不要挂在 afterprint 事件上** ——
       浏览器在用户取消打印时同样触发它,会记出假的「已打」。

    kind=sheet 用 board_no(组装单按板出),kind=kid 用 item_ids(子件标签按点数行出),
    其余用 unit_ids(面单/小标签按单元出)。
    """

    kind: Literal["label", "tag", "sheet", "kid"]
    unit_ids: List[int] = Field(default_factory=list)
    item_ids: List[int] = Field(default_factory=list)
    board_no: Optional[str] = Field(None, max_length=64)
    undo: bool = False
