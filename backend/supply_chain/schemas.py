from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from supply_chain.requirements import validate_requirements


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Version(Strict):
    version: int = Field(ge=1)


class Reason(Version):
    reason: str = Field(min_length=1, max_length=2000)


class RiskWaiver(Reason):
    job_id: int = Field(gt=0, strict=True)
    acknowledged: bool = Field(strict=True)

    @field_validator("acknowledged")
    @classmethod
    def explicit_confirmation(cls, value):
        if not value:
            raise ValueError("请明确确认跳过本次AI风险筛查")
        return value


class DirectRegistration(Reason):
    job_id: int = Field(gt=0, strict=True)
    acknowledged: bool = Field(strict=True)

    @field_validator("acknowledged")
    @classmethod
    def explicit_confirmation(cls, value):
        if not value:
            raise ValueError("请明确确认本次直接录入")
        return value


class TransferReview(Reason):
    reviewer_id: int = Field(gt=0, strict=True)


class Assign(Version):
    assignee_id: int = Field(gt=0)
    due_date: date | None = None
    reason: str = Field(default="", max_length=2000)


class AssignmentItem(Version):
    id: int = Field(gt=0)


class BatchAssign(Strict):
    items: list[AssignmentItem] = Field(min_length=1, max_length=100)
    assignee_id: int = Field(gt=0)
    due_date: date | None = None
    reason: str = Field(default="", max_length=2000)


class Confirm(Strict):
    row_numbers: list[int] = Field(default_factory=list, max_length=500)
    precheck_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Defaults(Strict):
    country: str = Field(default="", max_length=40)
    sale_price: float | None = Field(default=None, gt=0, le=1000000)
    shipping_mode: str = Field(default="", max_length=40)
    entry_mode: Literal["sourcing", "direct"] = "sourcing"
    direct_mode: Literal['standard', 'jingpu'] = 'standard'
    supplier_moq: int | None = Field(default=None, gt=0, le=10000000)
    product_measurements_confirmed: bool = False
    sheet_index: int | None = Field(default=None, ge=0, le=31, strict=True)

    @model_validator(mode="after")
    def direct_sheet_only(self):
        if self.direct_mode == 'jingpu' and self.entry_mode != 'direct':
            raise ValueError('精铺直接录入不能用于供应链寻源')
        if self.sheet_index is not None and self.entry_mode != "direct":
            raise ValueError("工作表选择仅适用于运营直接录入")
        return self


class Requirements(Version):
    product_name: str = Field(min_length=1, max_length=300)
    requirements: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def bounded(self):
        self.requirements = validate_requirements(self.product_name, self.requirements)
        return self


class ImportComponent(Strict):
    sku: str = Field(min_length=1, max_length=100)
    quantity: int = Field(gt=0, le=10000000, strict=True)
    existing: bool = False


class ImportComposition(Strict):
    product_type: Literal["single", "combo"]
    components: list[ImportComponent] = Field(default_factory=list, max_length=50)


class ImportRowEdit(Version):
    sku: str | None = Field(default=None, min_length=1, max_length=100)
    product_name: str = Field(min_length=1, max_length=300)
    requirements: dict = Field(default_factory=dict)
    composition: ImportComposition | None = None

    @field_validator("sku")
    @classmethod
    def valid_sku(cls, value):
        if value is not None:
            from supply_chain.archive import image_names
            from supply_chain.registration_gateway import RegistrationError
            try:
                image_names(value, 1)
            except RegistrationError as exc:
                raise ValueError(str(exc)) from None
        return value

    @model_validator(mode="after")
    def bounded(self):
        validate_requirements(self.product_name, self.requirements, entry_mode="direct")
        return self


class ProcurementComponent(Strict):
    product_name: str = Field(default="", max_length=300)
    supplier_name: str = Field(default="", max_length=200)
    platform: str = Field(default="", max_length=60)
    url: str = Field(default="", max_length=2000)
    sku_spec: str = Field(default="", max_length=1000)
    quantity: int = Field(default=1, gt=0, le=999999, strict=True)
    product_price: float | None = Field(default=None, gt=0, le=10000000)
    moq: int | None = Field(default=None, gt=0, le=10000000)
    lead_days: int | None = Field(default=None, ge=0, le=3650)

    @field_validator("url")
    @classmethod
    def http_link(cls, value):
        if value:
            parsed = urlsplit(value)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or any(ord(c) < 32 for c in value):
                raise ValueError("供应商链接须为不含账号密码的 HTTP/HTTPS 地址")
        return value


class CandidateData(Strict):
    id: int | None = Field(default=None, gt=0)
    supplier_name: str = Field(default="", max_length=200)
    platform: str = Field(default="", max_length=60)
    url: str = Field(default="", max_length=2000)
    sku_spec: str = Field(default="", max_length=1000)
    price: float | None = Field(default=None, gt=0, le=10000000)
    product_price: float | None = Field(default=None, gt=0, le=10000000)
    purchase_freight: float | None = Field(default=None, ge=0, le=10000000)
    currency: Literal["CNY", "GBP", "EUR", "USD", "CAD", "AUD"] = "CNY"
    moq: int | None = Field(default=None, gt=0, le=10000000)
    lead_days: int | None = Field(default=None, ge=0, le=3650)
    product_length_cm: float | None = Field(default=None, gt=0, le=10000)
    product_width_cm: float | None = Field(default=None, gt=0, le=10000)
    product_height_cm: float | None = Field(default=None, gt=0, le=10000)
    net_weight_g: float | None = Field(default=None, gt=0, le=100000000)
    package_length_cm: float | None = Field(default=None, gt=0, le=10000)
    package_width_cm: float | None = Field(default=None, gt=0, le=10000)
    package_height_cm: float | None = Field(default=None, gt=0, le=10000)
    gross_weight_g: float | None = Field(default=None, gt=0, le=100000000)
    measure_source: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=5000)
    evidence_asset_ids: list[int] = Field(default_factory=list, max_length=10)
    photo_asset_ids: list[int] = Field(default_factory=list, max_length=6)
    components: list[ProcurementComponent] = Field(default_factory=list, max_length=50)

    @field_validator("url")
    @classmethod
    def http_link(cls, value):
        if value:
            parsed = urlsplit(value)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or any(ord(c) < 32 for c in value):
                raise ValueError("供应商链接须为不含账号密码的 HTTP/HTTPS 地址")
        return value


class SaveCandidate(Version):
    candidate: CandidateData


class ForwardReference(Version):
    recipient_ids: list[int] = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=1000)


class CancelledProductEdit(Requirements):
    candidate: CandidateData


class RegistrationCorrection(Requirements):
    candidate: CandidateData | None = None


class Submit(Version):
    outcome: Literal["found", "not_found"]
    candidate_id: int | None = None
    reason_code: Literal["cost", "size", "weight", "moq", "material", "quality", "unavailable", "other"] | None = None
    reason: str = Field(default="", max_length=2000)


class Review(Version):
    decision: Literal["approve", "reject", "return", "return_to_operator", "close_failed"]
    reason: str = Field(default="", max_length=2000)
