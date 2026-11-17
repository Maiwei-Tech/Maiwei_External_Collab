from datetime import date
from typing import Literal
from urllib.parse import urlparse
from uuid import UUID
from pydantic import BaseModel, Field, model_validator


class SettingsInput(BaseModel):
    warehouse_ids: list[int] = Field(min_length=1, max_length=60)
    effective_from: date
    auto_refresh: bool = False
    version: int = Field(ge=0)

    @model_validator(mode="after")
    def unique_warehouses(self):
        if len(set(self.warehouse_ids)) != len(self.warehouse_ids) or min(self.warehouse_ids) <= 0:
            raise ValueError("仓库编号必须为正整数且不重复")
        return self


class ReportInput(BaseModel):
    month: date
    request_id: UUID


class ApprovalEvidence(BaseModel):
    instance_code: UUID
    url: str = Field(max_length=1000)
    start: date
    end: date
    quantity: int = Field(gt=0, le=100000000)
    status: Literal["approved", "revoked"]
    verified: Literal[True]

    @model_validator(mode="after")
    def validate_evidence(self):
        host = urlparse(self.url)
        if host.scheme != "https" or not (host.hostname == "feishu.cn" or (host.hostname or "").endswith(".feishu.cn")) or host.username or host.password:
            raise ValueError("请填写 HTTPS 飞书审批实例链接")
        if str(self.instance_code).lower() not in self.url.lower():
            raise ValueError("请填写包含实例编号的审批详情链接，应用分享链接不能作为通过凭证")
        if self.end < self.start:
            raise ValueError("审批截止日期不能早于开始日期")
        return self


class ReviewInput(BaseModel):
    request_id: UUID
    run_id: int = Field(gt=0)
    revision: int = Field(ge=0)
    product_kind: Literal["finished", "component"]
    owner_user_id: int = Field(gt=0)
    age_start: date
    reason: str = Field(min_length=2, max_length=500)
    approvals: list[ApprovalEvidence] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def no_duplicate_approval(self):
        ids = [a.instance_code for a in self.approvals]
        if len(set(ids)) != len(ids):
            raise ValueError("同一批次不能重复登记相同审批实例")
        if not self.reason.strip():
            raise ValueError("请填写核对依据")
        return self
