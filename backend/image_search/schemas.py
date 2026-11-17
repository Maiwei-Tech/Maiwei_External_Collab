from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class SearchMode(str, Enum):
    whole = "whole"
    parts = "parts"


class SimilarImageItem(BaseModel):
    id: int
    sku_code: str


class SearchResultItem(BaseModel):
    id: int
    score: float = Field(ge=0, le=1)


class DetailedSearchResultItem(SearchResultItem):
    sku_code: str
    product_name: str
    supplier_name: str
    purchase_cost: float
    similar_items: list[SimilarImageItem]


class SearchResponse(BaseModel):
    query_id: str
    total: int
    can_view_details: bool
    results: list[DetailedSearchResultItem | SearchResultItem]


class HealthSync(BaseModel):
    last_sync: str | None = None
    days_ago: float | None = None
    stale: bool = False
    note: str = ""


class HealthResponse(BaseModel):
    status: str
    indexed_vectors: int = 0
    sync: HealthSync | None = None
