from datetime import date
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from restock_board.supply_dispatch import Execute as ConfirmedExecute
from stock_check.schemas import ExportRequest, WarehouseScope, PlanRow


class BatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    source: Literal["merchandising", "restock", "stock_check"]
    source_input: dict


class StockLink(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    sku: str = Field(min_length=1, max_length=64)
    msku: str = Field(default="", max_length=256)
    asin: str = Field(default="", max_length=32)
    fnsku: str = Field(default="", max_length=256)


class ApprovalOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    ship_date: date
    battery: Literal["是", "否"]
    transport_preference: Literal["cost", "speed", "stable", "urgent"] = "cost"
    lane: Literal["AIR", "SEA", "TRUCK"] = "SEA"  
    requirements: str = Field(default="", max_length=500)
    note: str = Field(default="", max_length=500)
    product_attribute: str = Field(default="", max_length=80)
    stock_links: list[StockLink] = Field(default_factory=list, max_length=300)


class Execute(ConfirmedExecute):
    
    missing_erp_note: str | None = Field(default=None, max_length=500)


class StockInput(ExportRequest, WarehouseScope):
    model_config = ConfigDict(extra="forbid")
    
    items: list[PlanRow] = Field(min_length=1, max_length=300)
