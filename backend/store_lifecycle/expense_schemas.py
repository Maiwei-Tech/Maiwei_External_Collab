from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FieldOption(StrictBody):
    label: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=120)


class ApproverOption(StrictBody):
    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    label: str = Field(min_length=1, max_length=120)
    user_id: str = Field(min_length=1, max_length=120, pattern=r"^[a-zA-Z0-9._-]+$")

    @field_validator("user_id")
    @classmethod
    def native_user_id(cls, value):
        if value.startswith(("ou_", "on_", "od-")):
            raise ValueError("须配置飞书原生user_id")
        return value


class ExpenseFieldConfig(StrictBody):
    """Auditable scalar inputs, not arbitrary upstream widgets or nested forms."""
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    label: str = Field(min_length=1, max_length=120)
    type: Literal["input", "textarea", "number", "radioV2", "date"] = "input"
    required: StrictBool = False
    max_length: StrictInt = Field(default=500, ge=1, le=2000)
    options: list[FieldOption] = Field(default_factory=list, max_length=100)

    @field_validator("options", mode="before")
    @classmethod
    def legacy_options(cls, value):
        return [{"label": x, "value": x} if isinstance(x, str) else x for x in value] if isinstance(value, list) else value


class ExpenseInput(StrictBody):
    client_request_id: UUID
    shop: UUID
    category: str = Field(min_length=1, max_length=80)
    amount: Decimal = Field(gt=0, lt=Decimal("100000000000000"), max_digits=18, decimal_places=4)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    reason: str = Field(min_length=1, max_length=500)
    extended_fields: dict[str, Any] = Field(default_factory=dict)

    @field_validator("amount", mode="before")
    @classmethod
    def decimal_input(cls, value):
        if isinstance(value, (float, bool)):
            raise ValueError("金额请使用十进制字符串")
        return value


class ExpenseEdit(StrictBody):
    version: StrictInt = Field(ge=1)
    shop: UUID | None = None
    category: str | None = Field(default=None, min_length=1, max_length=80)
    amount: Decimal | None = Field(default=None, gt=0, lt=Decimal("100000000000000"), max_digits=18, decimal_places=4)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    reason: str | None = Field(default=None, min_length=1, max_length=500)
    extended_fields: dict[str, Any] | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def decimal_input(cls, value):
        return ExpenseInput.decimal_input(value)


class Version(StrictBody):
    version: StrictInt = Field(ge=1)


class Submit(Version):
    preview_token: str = Field(min_length=20, max_length=200)
    confirmed: StrictBool


class Resubmit(StrictBody):
    reason: str = Field(min_length=1, max_length=500)


class LinkInstance(StrictBody):
    instance_code: str = Field(min_length=1, max_length=128,
        pattern=r'^([A-Za-z0-9_-]{1,100}|https://go\.feishu\.cn/approval/s/[A-Za-z0-9_-]{1,64}/?)$')


class LinkInput(LinkInstance):
    flow_type: str = Field(pattern=r"^(SHOP_APPLICATION|SHOP_DISABLE|EXPENSE|PAYMENT)$")
    allocation_note: str = Field(min_length=1, max_length=500)
    selection_token: str | None = Field(default=None, max_length=160, pattern=r'^[1-9][0-9]{0,2}\.[0-9]{1,12}\.[a-f0-9]{64}$')
