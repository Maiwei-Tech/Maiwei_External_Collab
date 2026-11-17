"""Bounded read-only analytics request contracts."""
from typing import Literal

from pydantic import BaseModel, Field


class InsightFilters(BaseModel):
    site: str = Field("all", max_length=12)
    business: Literal["all", "jp", "ph", "unknown"] = "all"
    team: str = Field("all", max_length=100)
    days: Literal[7, 28, 90] = 28


class ImageScanRequest(BaseModel):
    max_images: int = Field(3, ge=1, le=3)
