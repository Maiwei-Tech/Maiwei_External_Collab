from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator


class StrictBody(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class ProfileCreate(StrictBody):
    name: str = Field(min_length=1, max_length=120)
    region: str = Field(min_length=1, max_length=40)
    portal_store_id: int | None = Field(default=None, gt=0)
    reason: str = Field(min_length=1, max_length=1000)


class BulkConnect(StrictBody):
    preview: str = Field(pattern=r'^[a-f0-9]{64}$')
    store_ids: set[int] = Field(min_length=1)


class MonitoringChange(StrictBody):
    version: int = Field(ge=1, strict=True)
    monitored: StrictBool


class EventWrite(StrictBody):
    action: Literal['BIND_IDENTITY', 'OPEN_CONFIRMED', 'HANDOVER', 'START_NURTURE', 'FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT', 'IMPORT_OLD', 'STOP_REQUEST', 'STOP_CONFIRM', 'RESTORE', 'RENAME', 'OWNER_CHANGE', 'ACCOUNT_STATUS', 'NURTURE_EVIDENCE', 'STOP_ITEM', 'LISTING_CREATED', 'LISTING_OBSERVED', 'SHIPMENT_DISPATCHED', 'LOGISTICS_SIGNED', 'AMAZON_RECEIVED', 'INVENTORY_AVAILABLE', 'AD_CHANGED', 'VERIFY_EVENT', 'CORRECT_EVENT']
    version: int = Field(ge=1)
    occurred_at: datetime | None = None
    occurred_date: date | None = None
    payload: dict = Field(default_factory=dict)
    evidence: list[str] = Field(default_factory=list, max_length=5)
    preview_token: str | None = Field(default=None, max_length=3000)
    client_request_id: str | None = Field(default=None, max_length=100)

    @field_validator('occurred_at')
    @classmethod
    def aware(cls, value):
        if value and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError('发生时间必须带时区')
        return value


class EvidenceWrite(StrictBody):
    version: int = Field(ge=1)
    seller_sku: str = Field(min_length=1, max_length=200)
    asin: str | None = Field(default=None, max_length=40)
    occurred_date: date
    source: str = Field(min_length=1, max_length=40)
    source_event_id: str | None = Field(default=None, max_length=200)
    source_event_ref: str | None = Field(default=None, max_length=36)
    is_parent: bool | None = None
    first_creation: bool | None = None
    reason: str = Field(min_length=1, max_length=1000)
    attachments: list[str] = Field(default_factory=list, max_length=5)


class DayVerify(StrictBody):
    version: int = Field(ge=1)
    evidence_id: str | None = None
    decision: Literal['VERIFIED', 'REJECTED', 'CONFIRM_MISSING', 'EXEMPT']
    reason: str = Field(min_length=1, max_length=1000)
    evidence: list[str] = Field(default_factory=list, max_length=5)
    is_parent: StrictBool | None = None
    first_creation: StrictBool | None = None
    preview_token: str | None = Field(default=None, max_length=3000)


class BenefitCreate(StrictBody):
    scope: Literal['SHOP', 'SELLER']
    profile_ids: list[str] = Field(min_length=1, max_length=100)
    seller_id: str | None = Field(default=None, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    policy_key: str = Field(min_length=1, max_length=120)
    policy_source: str = Field(min_length=1, max_length=1000)
    policy_version: str = Field(min_length=1, max_length=80)
    value_kind: Literal['CREDIT', 'CASH_REBATE', 'DISCOUNT', 'ESTIMATE'] = 'CREDIT'


class BenefitVerify(StrictBody):
    version: int = Field(ge=1)
    qualification: Literal['PENDING', 'APPLICABLE', 'NOT_APPLICABLE']
    usage_status: Literal['UNCLAIMED', 'AVAILABLE', 'EXHAUSTED', 'EXPIRED'] | None = None
    currency: str | None = Field(default=None, pattern=r'^[A-Z]{3}$')
    amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    used: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    remaining: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    starts_on: date | None = None
    claim_deadline: date | None = None
    use_deadline: date | None = None
    start_basis: str | None = Field(default=None, max_length=500)
    evidence: list[str] = Field(default_factory=list, max_length=5)
    reason: str = Field(min_length=1, max_length=1000)
