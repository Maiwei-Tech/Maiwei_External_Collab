from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class RunRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start: date | None = None
    end: date | None = None
    date_basis: Literal['order_time', 'create_time'] = 'order_time'
    group: Literal['all','jingpu','puhuo','australia','shein'] = 'all'
    keyword: str = Field(default='', max_length=100)
    sku: str = Field(default='', max_length=255)
    currency: str = Field(default='', max_length=20)
    ai_limit: int = Field(default=5, ge=0, le=50)
    candidate_scope: Literal['top'] = 'top'


class SettingsInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ai_enabled: bool = True
    ai_limit: int = Field(default=5, ge=0, le=50)
    daily_call_cap: int = Field(default=50, ge=1, le=500)
    weekly_enabled: bool = False
    weekday: int = Field(default=0, ge=0, le=6)
    hour: int = Field(default=9, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)
    window_days: int = Field(default=90, ge=7, le=367)
    group: Literal['all','jingpu','puhuo','australia','shein'] = 'all'


class FeedbackInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['adopted','not_applicable','negotiating','quoted','purchased']
    note: str = Field(min_length=1, max_length=2000)
    quoted_price: float | None = Field(default=None, gt=0, le=1e9)
    valid_until: date | None = None


class Reason(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: str = Field(min_length=5, max_length=1000)
    refs: list[str] = Field(min_length=1, max_length=20)


class Action(BaseModel):
    model_config = ConfigDict(extra='forbid')
    strategy: str = Field(max_length=60)
    text: str = Field(min_length=5, max_length=1000)
    refs: list[str] = Field(min_length=1, max_length=20)


class NegotiationAngle(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(max_length=60)
    diagnosis: str = Field(min_length=20, max_length=900)
    request: str = Field(min_length=20, max_length=900)
    target: str | None = Field(default=None, min_length=15, max_length=900)
    fallback: str = Field(min_length=15, max_length=700)
    exchange: str = Field(min_length=10, max_length=600)
    objection_response: str = Field(min_length=20, max_length=900)
    refs: list[str] = Field(min_length=1, max_length=32)
    evidence_ids: list[str] = Field(min_length=0, max_length=12)


class NegotiationMemo(BaseModel):
    model_config = ConfigDict(extra='forbid')
    position: str = Field(min_length=40, max_length=1200)
    angles: list[NegotiationAngle] = Field(min_length=1, max_length=6)
    opening_script: str = Field(min_length=60, max_length=2000)
    stop_conditions: str = Field(min_length=20, max_length=900)


class ModelPlan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    conclusion: str = Field(min_length=5, max_length=1200)
    reasons: list[Reason] = Field(min_length=2, max_length=6)
    actions: list[Action] = Field(min_length=1, max_length=6)
    tradeoffs: list[Reason] = Field(min_length=1, max_length=6)
    negotiation: NegotiationMemo | None = None
