from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ReportQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: date | None = None
    end: date | None = None
    date_basis: Literal["create_time", "order_time"] = "order_time"
    group: Literal["all", "jingpu", "puhuo", "australia", "shein"] = "all"
    keyword: str = Field(default="", max_length=100)
    scope: Literal["all", "top"] = "all"
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=10, le=200)
    view: Literal["products", "records", "suppliers"] = "products"
    top: int | None = Field(default=None, ge=1, le=200)
