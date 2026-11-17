import re
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class WeeklyTestRunRequest(BaseModel):
    shop: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9]+-[A-Z]{2}$")
    recipient_user_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")


class ShopBase(BaseModel):
    shop_name: str = Field(min_length=1, max_length=32)
    operator_name: str = Field(min_length=1, max_length=32)
    folder_override: Optional[str] = Field(default=None, max_length=255)
    local_wid: str = Field(default="15287", min_length=1, max_length=16)
    
    earliest_run_at: Optional[str] = Field(default=None, max_length=5)
    
    
    backfill_cols: Optional[str] = Field(default=None, max_length=200)
    sheet_name: Optional[str] = Field(default=None, max_length=64)
    file_pattern: Optional[str] = Field(default=None, max_length=120)
    sales_scope: str = "self"
    zero_fill: bool = True

    @field_validator("sales_scope")
    @classmethod
    def _valid_scope(cls, v: str) -> str:
        v = (v or "self").strip() or "self"
        if v not in ("self", "pan_eu"):
            raise ValueError("只能是 self(只查本店) 或 pan_eu(同前缀汇总、排除 -UK)")
        return v
    enabled: bool = True
    sort_order: int = 0
    remark: Optional[str] = Field(default=None, max_length=200)

    @field_validator("earliest_run_at")
    @classmethod
    def _valid_hhmm(cls, v: Optional[str]) -> Optional[str]:
        v = (v or "").strip()
        if not v:
            return None
        if not _HHMM.match(v):
            raise ValueError("要写成 HH:MM,如 16:30")
        return v

    @field_validator("shop_name", "operator_name", "local_wid")
    @classmethod
    def _strip_required(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("不能为空")
        return v

    @field_validator("folder_override", "remark", "sheet_name", "file_pattern", "backfill_cols")
    @classmethod
    def _strip_optional(cls, v: Optional[str]) -> Optional[str]:
        v = (v or "").strip()
        return v or None


class ShopCreate(ShopBase):
    pass


class ShopUpdate(ShopBase):
    pass


class ShopOut(ShopBase):
    id: int
    
    
    resolved_folder: Optional[str] = None
    folder_source: str = "override"
    
    
    team: Optional[str] = None
    
    warehouse_name: Optional[str] = None
    
    business_line: Optional[str] = None

    model_config = {"from_attributes": True}


class BulkEnabledIn(BaseModel):
    """批量启停。只动 `enabled` 一个字段 —— 别的字段一律不碰,免得顺手覆盖了人家刚改的配置。"""

    ids: List[int] = Field(min_length=1, description="要改的店铺 id,不能为空")
    enabled: bool

    @field_validator("ids")
    @classmethod
    def _dedupe(cls, v: List[int]) -> List[int]:
        out = list(dict.fromkeys(v))          
        if not out:
            raise ValueError("至少要选一个店铺")
        if len(out) > 500:
            raise ValueError("一次最多改 500 个")
        return out


class BulkEnabledOut(BaseModel):
    changed: int = Field(description="真正改动的行数(本来就是这个状态的不算)")
    missing: List[int] = Field(default_factory=list, description="清单里找不到的 id")


class ShopListOut(BaseModel):
    items: List[ShopOut]
    operators: List[str]
    
    warehouses: Dict[str, str] = {}


class SnapshotOut(BaseModel):
    """取数快照的概要。不带 sales/fba/grade 的完整 JSON —— 一个店铺几百个 ASIN,列表里放不下。"""

    shop_name: str
    stat_date: str
    status: str
    error: Optional[str] = None
    sales_count: Optional[int] = None
    fba_count: Optional[int] = None
    grade_count: Optional[int] = None
    
    grade_snapshot_date: Optional[str] = None
    collected_at: Optional[str] = None


class SnapshotListOut(BaseModel):
    stat_date: str
    items: List[SnapshotOut]
    
    missing: List[str]


class RunRequest(BaseModel):
    """三个入口共用一个请求体:两个都不填 = 全量。"""

    shop_name: Optional[str] = None
    operator_name: Optional[str] = None
    stat_date: Optional[str] = None

    @field_validator("shop_name", "operator_name", "stat_date")
    @classmethod
    def _strip(cls, v: Optional[str]) -> Optional[str]:
        v = (v or "").strip()
        return v or None


class RunOut(BaseModel):
    shop_name: str
    stat_date: str
    status: str
    
    stage: Optional[str] = None
    message: Optional[str] = None
    source_path: Optional[str] = None
    output_path: Optional[str] = None
    
    wrote_back: bool = False
    trigger: Optional[str] = None
    duration_ms: Optional[int] = None
    timings_ms: Optional[Dict[str, int]] = None
    finished_at: Optional[str] = None
    feishu_status: Optional[str] = None
    feishu_error: Optional[str] = None
    feishu_duration_ms: Optional[int] = None


class SendSettingIn(BaseModel):
    enabled: Optional[bool] = None
    rest_days_enabled: Optional[bool] = None


class SendSettingOut(BaseModel):
    enabled: bool
    rest_days_enabled: bool
    drive_ready: bool


class BatchProgressOut(BaseModel):
    id: str
    status: str
    shop_count: int
    elapsed_ms: int
    write_elapsed_ms: Optional[int] = None
    send_duration_ms: Optional[int] = None
    send_pending: int = 0
    send_running: int = 0
    send_failed: int = 0


class DailyTimingOut(BaseModel):
    batch_count: int
    write_elapsed_ms: Optional[int] = None
    scheduled_elapsed_ms: Optional[int] = None
    manual_elapsed_ms: Optional[int] = None
    send_duration_ms: Optional[int] = None
    send_pending: int = 0
    send_running: int = 0
    send_failed: int = 0


class RunListOut(BaseModel):
    stat_date: str
    
    nas_write_enabled: bool
    output_dir: Optional[str] = None
    latest_batch: Optional[BatchProgressOut] = None
    daily_timing: Optional[DailyTimingOut] = None
    items: List[RunOut]
    
    missing: List[str]
