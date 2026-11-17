from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

TOOL_ROUTE = "/fba-precheck/index"
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ITEMS = 1000
BATCH_SIZE = 5

Status = Literal["pass", "blocked", "review", "unknown"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]


class PlanItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_number: int = Field(ge=1, le=3000, strict=True)
    sku: ShortText = ""
    name: Annotated[str, StringConstraints(max_length=500)] = ""
    msku: ShortText = ""
    fnsku: ShortText = ""
    asin: ShortText = ""
    quantity: int | None = Field(default=None, ge=1, le=500000, strict=True)
    input_issues: list[ShortText] = Field(default_factory=list, max_length=8)


class PlanPreview(BaseModel):
    store_id: int
    shop_name: str
    items: list[PlanItem]
    skipped_zero: int


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_id: int = Field(gt=0, strict=True)
    items: list[PlanItem] = Field(min_length=1, max_length=BATCH_SIZE)

    @model_validator(mode="after")
    def unique_rows(self):
        if len({item.row_number for item in self.items}) != len(self.items):
            raise ValueError("同批次行号不能重复")
        return self


class CheckResult(BaseModel):
    key: str
    label: str
    status: Status
    message: str
    action: str = ""
    codes: list[str] = Field(default_factory=list)


class ItemResult(BaseModel):
    row_number: int
    amazon_asin: str = ""
    amazon_fnsku: str = ""
    amazon_name: str = ""
    status: Status
    complete: bool
    checked_at: str
    checks: list[CheckResult]


class BatchResponse(BaseModel):
    items: list[ItemResult]


class RecordSummary(BaseModel):
    id: str
    store_id: int
    shop_name: str
    file_name: str
    total_rows: int
    checked_rows: int
    completed_rows: int
    created_at: str
    updated_at: str
    last_checked_at: str | None
    running: bool


class RecordDetail(RecordSummary, PlanPreview):
    results: list[ItemResult]
    active_rows: list[int]
    reused: bool = False


class RecordList(BaseModel):
    items: list[RecordSummary]
    total: int


class RecordBatch(RecordSummary):
    results: list[ItemResult]


class RecordCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_numbers: list[Annotated[int, Field(ge=1, le=3000, strict=True)]] = Field(min_length=1, max_length=BATCH_SIZE)
    refresh: bool = False

    @model_validator(mode="after")
    def unique_rows(self):
        if len(set(self.row_numbers)) != len(self.row_numbers):
            raise ValueError("同批次行号不能重复")
        return self
