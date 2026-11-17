"""位置管理的请求体。三种位置的「名字」语义不同,所以不共用一个模型。"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class NameRequest(BaseModel):
    """暂存位 / 货架的名字。

    ⚠️ 两者的「名字」不是一回事:
      · 暂存位的 name **就是**标识本身(表里只有 id/name,没有码)
      · 货架的 name 只是**别名**,真正的标识是系统发的 10 位纯数字 code,
        改名不动任何入库记录、也不用重印标签
    """

    name: str = Field(..., min_length=1, max_length=64)


class BoardRequest(BaseModel):
    """新建或改名周转板。

    板号是现场条码(如 A01/A02/A03)，人工输入；改名后需要更换标签。
    """

    board_no: str = Field(..., min_length=1, max_length=64)


class LabelPaper(BaseModel):
    """热敏纸尺寸(mm)。后端会钳到 20–300。"""

    w: Optional[float] = None
    h: Optional[float] = None


class ReturnHandlerRequest(BaseModel):
    """加一名退货员 —— 从门户用户里选,不填名字(名字取用户当时的 full_name 快照)。"""

    user_id: int


class UrgentRecipientRequest(BaseModel):
    """加一名加急推送对象(批次 F4)—— 同退货员:从门户用户里选,名字取当时的快照。"""

    user_id: int


class PackOptionCreateRequest(BaseModel):
    """See the collaboration README for environment and data scope."""

    kind: str = Field(..., max_length=32)
    name: str = Field(..., min_length=1, max_length=255)
    category: Optional[str] = Field(None, max_length=64)


class PackOptionRenameRequest(BaseModel):
    """改名 / 改大类。**只影响以后** —— 历史单元上存的是名字快照,一个字都不动。"""

    name: str = Field(..., min_length=1, max_length=255)
    category: Optional[str] = Field(None, max_length=64)


class PackOptionActiveRequest(BaseModel):
    """停用 / 启用。

    🔴 名录**没有删除**,只有停用 —— 停用的项现场选不到,历史单子照常显示。
       真删了「这个名字当初是从哪来的」就查不回来了。
    """

    active: bool
