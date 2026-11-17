"""自动服务公开状态与动作契约。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, StrictBool, field_validator


Status = Literal["QUEUED", "RUNNING", "FAILED", "PARTIAL_SUCCESS", "NEEDS_RECONCILIATION", "COMPLETED", "MANUAL_TAKEN_OVER", "WAITING_DATA"]


class Receipt(BaseModel):
    jobId: str
    status: Status
    step: str
    reused: bool
    statusUrl: str


class ManualRun(BaseModel):
    runId: int
    status: str
    inboundPlanId: str | None = None
    shipmentCodes: list[str] = Field(default_factory=list)
    warehouses: list[str] = Field(default_factory=list)
    confirmationNeedsReview: bool = False


class ManualInvoice(BaseModel):
    invoiceId: int
    fbaCode: str


class JobState(BaseModel):
    jobId: str
    clientId: str
    serialNumber: str
    shopName: str
    vendor: str | None = None
    status: Status
    step: str
    runId: int | None = None
    invoiceId: int | None = None
    manualRun: ManualRun | None = None
    relatedManualRun: ManualRun | None = None
    manualInvoice: ManualInvoice | None = None
    attempt: int
    shipmentCodes: list[str] = Field(default_factory=list)
    artifacts: dict[str, Any] = Field(default_factory=dict)
    comments: dict[str, str] = Field(default_factory=dict)
    error: dict[str, str] | None = None
    originalError: dict[str, str] | None = None
    materialRequestId: str | None = None
    materialIssues: list[dict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    allowedActions: list[str] = Field(default_factory=list)
    createdAt: datetime
    updatedAt: datetime
    heartbeatAt: datetime | None = None


class ConfirmAbsent(BaseModel):
    checkId: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]+$")
    confirmedAbsent: StrictBool
    target: Literal["automatic", "manual"]

    @field_validator("confirmedAbsent")
    @classmethod
    def require_confirmation(cls, value):
        if not value:
            raise ValueError("需要明确确认本票未创建")
        return value
