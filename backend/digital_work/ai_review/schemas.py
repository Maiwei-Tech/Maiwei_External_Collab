from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class EditStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    answers: dict[str, str]

    @field_validator("answers")
    @classmethod
    def bounded_answers(cls, value):
        if len(value) > 8 or any(len(v) > 6000 for v in value.values()):
            raise ValueError("每项最多6000字")
        return {k: v.strip() for k, v in value.items()}


class ConfirmStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    role: Literal["business", "finance", "technical"]
    outcome: Literal["approved", "conditional", "returned"]
    note: str = Field(min_length=5, max_length=3000)
    attested: Literal[True]

    @field_validator("note")
    @classmethod
    def meaningful_note(cls, value):
        if len(value.strip()) < 5:
            raise ValueError("请填写至少5字的依据、修改要求或保留意见")
        return value.strip()
