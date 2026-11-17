from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from typing import Any, Literal


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class TraceInput(Input):
    carrier: str = Field(min_length=1, max_length=120)
    tracking: str = Field(min_length=6, max_length=100, pattern=r'^[A-Za-z0-9-]+$')
    receiver_tel: SecretStr | None = None

    @field_validator('receiver_tel')
    @classmethod
    def valid_phone(cls, value):
        if value is not None:
            import re
            raw = value.get_secret_value()
            if not re.fullmatch(r'(?:[0-9]{4}|1[0-9]{10})', raw):
                raise ValueError('invalid receiver telephone')
        return value


class ClientCreate(Input):
    name: str = Field(min_length=1, max_length=100)
    daily_limit: int = Field(ge=1, le=100000)
    minute_limit: int = Field(default=60, ge=1, le=600)


class ClientUpdate(Input):
    name: str = Field(min_length=1, max_length=100)
    enabled: bool
    daily_limit: int = Field(ge=1, le=100000)
    minute_limit: int = Field(ge=1, le=600)
    version: str = Field(pattern=r'^[a-f0-9]{64}$')


class CacheInput(Input):
    carrier: str = Field(min_length=1, max_length=120)
    tracking: str = Field(min_length=6, max_length=100, pattern=r'^[A-Za-z0-9-]+$')


class CacheInvalidate(CacheInput):
    version: str = Field(pattern=r'^[a-f0-9]{64}$')


class RotateKey(Input):
    version: str = Field(pattern=r'^[a-f0-9]{64}$')


class TraceEvent(BaseModel):
    time: str | None = None
    description: str


class TraceResult(BaseModel):
    request_id: str
    carrier: str
    tracking: str
    status: Literal['signed', 'not_confirmed', 'unavailable', 'running']
    source: Literal['cache', 'apispace']
    queried_at: str
    permanent: bool
    expires_at: str | None
    signed_at: str | None = None
    sign_verified: bool | None = None
    signed_detail: str | None = None
    history: list[TraceEvent] = Field(default_factory=list)
    error_kind: str | None = None
    error_message: str | None = None
    http_status: int | None = None
    provider_code: str | None = None
    detail: str | None = None
    retry_after: str | None = None
    last_success: dict[str, Any] | None = None
