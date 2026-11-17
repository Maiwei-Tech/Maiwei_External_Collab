from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from .periods import ReturnsJobRequest

class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shops: list[str] = Field(min_length=1, max_length=200)
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")

    @field_validator("shops")
    @classmethod
    def valid_shops(cls, names):
        return sorted({ReturnsJobRequest(shop=name).shop for name in names})

class SettingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shops: list[str] = Field(max_length=200)
    send_enabled: bool = False
    digital_recipients: list[str] = Field(default_factory=list, max_length=20)
    activation_month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")

    @field_validator("digital_recipients")
    @classmethod
    def valid_recipients(cls, values):
        names = [v.strip() for v in values]
        if any(not name or len(name) > 100 or name == "数字化" for name in names) or len(names) != len(set(names)):
            raise ValueError("请选择不同的有效员工姓名")
        return names

    @field_validator("shops")
    @classmethod
    def valid_shops(cls, names):
        return sorted({ReturnsJobRequest(shop=name).shop for name in names})

class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True]

class SendRequest(Confirmation):
    allow_partial: bool = False
