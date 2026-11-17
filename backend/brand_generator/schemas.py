"""Pydantic schemas — Brand Generator API."""
import json
import time
import urllib.parse
from typing import List, Optional
from datetime import datetime
from pydantic import BaseModel, Field, field_validator


WIPO_BASE_URL = "https://branddb.wipo.int/en/similarname/results"










_PREFIXES = [
    
    "BEL", "BRA", "BRU", "BYL", "CAL", "CAR", "CEN", "CIR", "CYR", "CLU",
    "DAL", "DEX", "DRA", "DYL",
    
    "FEL", "FIN", "FOR", "FYR", "GAL", "GRA", "GRY", "HAR", "HEL", "HYR",
    "JEX", "JOR", "JYN",
    
    "KAL", "KOR", "KRY", "KYN", "LAR", "LEO", "LIN", "LOR", "LUM", "LYN",
    
    "MAR", "MIR", "MON", "MYR", "NAR", "NEO", "NEX", "NOV", "NYR",
    
    "PAR", "PRO", "PYR", "QUI", "QUA", "RAV", "REL", "RIO", "RYN",
    
    "SAR", "SEL", "SOL", "SUR", "SYN", "TAL", "TRI", "TYR",
    "VAL", "VEL", "VEN", "VIR", "VOL", "VYR",
    
    "XAN", "XEN", "XIR", "ZAN", "ZEL", "ZER", "ZYR",
]

_MIDDLES = [
    
    "A", "E", "I", "O", "U", "Y",
    
    "AL", "AN", "AR", "AV", "AX", "EL", "EN", "ER", "EV", "EX",
    "IL", "IN", "IR", "IV", "IX", "OL", "ON", "OR", "OV", "OX",
    "UL", "UN", "UR", "YL", "YN", "YR",
]

_SUFFIXES = [
    
    "TEX", "TIX", "TON", "TRA", "TRI", "TYX",
    
    "NEX", "NIA", "NIX", "NOR", "NOV", "NUS",
    
    "LEX", "LIN", "LIS", "LON", "LOR", "LUX", "LYN",
    
    "VEX", "VIA", "VIO", "VIX", "VOX",
    
    "REX", "RIA", "RIO", "RIX", "RON", "RUS",
    
    "DEX", "DIA", "DIX", "DON", "DOR",
    "MEX", "MIA", "MIX", "MON", "MUS",
    
    "FEX", "FIN", "FIO", "FIX", "FON", "CON", "CUS", "CYX",
    "SON", "SUS", "SYX",
    
    "BON", "BRO", "BYX", "ZON", "ZUS", "ZYX",
    "KOR", "KYX", "WEX", "WOR", "HEX", "HYX",
    "PHI", "PHO", "PRO",
]


def generate_brand_name(count: int = 12) -> List[str]:
    """
    生成 N 个符合商标命名规范的随机品牌名。

    Args:
        count: 生成数量,1-30。前端在卡片被标记后用 count=1 补位。

    Returns:
        长度 7-12、全大写、彼此唯一的字符串列表。
    """
    import random

    rng = random.Random()
    names: List[str] = []
    seen: set[str] = set()
    
    max_attempts = max(200, count * 50)
    attempts = 0

    while len(names) < count and attempts < max_attempts:
        attempts += 1
        p = rng.choice(_PREFIXES)
        m = rng.choice(_MIDDLES)
        s = rng.choice(_SUFFIXES)
        name = (p + m + s).upper()
        if name in seen:
            continue
        if not (7 <= len(name) <= 12):
            continue
        seen.add(name)
        names.append(name)

    return names


def build_wipo_url(brand_name: str) -> str:
    """把品牌名构建成 WIPO branddb 搜索 URL（明文参数）。"""
    struct = {
        "_id": "884d",
        "boolean": "AND",
        "bricks": [
            {
                "_id": "884e",
                "key": "brandName",
                "value": brand_name,
                "strategy": "Simple"
            }
        ]
    }
    as_structure = urllib.parse.quote(json.dumps(struct, separators=(",", ":")))
    params = (
        f"sort=score%20desc&start=0&rows=30"
        f"&asStructure={as_structure}"
        f"&_={int(time.time() * 1000)}"
        f"&fg=_void_"
    )
    return f"{WIPO_BASE_URL}?{params}"


class GenerateRequest(BaseModel):
    count: int = Field(default=12, ge=1, le=30, description="生成数量")


class BrandItem(BaseModel):
    """单个品牌名及其 WIPO 搜索链接。"""
    name: str
    wipo_url: str


class GenerateResponse(BaseModel):
    items: List[BrandItem]


class RecordCreate(BaseModel):
    brand_name: str = Field(..., min_length=1, max_length=100)
    wipo_url: str = Field(..., min_length=1)
    
    
    
    
    
    
    status: str = Field(..., pattern="^(pending|usable|unusable|sent|used)$")
    notes: str = Field(default="")


class BrandRecordRow(BaseModel):
    """单条操作历史(团队视野共享)。"""
    id: int
    brand_name: str
    wipo_url: str
    status: str
    notes: str
    user_name: str
    is_mine: bool = False  
    created_at: datetime
    updated_at: datetime
    
    
    
    report_image_url: Optional[str] = None
    report_pdf_url: Optional[str] = None
    report_uploaded_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class RecordUpdate(BaseModel):
    
    status: Optional[str] = Field(None, pattern="^(pending|usable|unusable|sent|used)$")
    notes: Optional[str] = None


class HistoryListResponse(BaseModel):
    items: List[BrandRecordRow]
    total: int
    limit: int
    offset: int


class ReportUploadResponse(BaseModel):
    """上传 PDF 核名报告的返回 — 给前端决定 toast 文案 / 刷列表用。"""
    record_id: int
    brand_name: str
    was_new_record: bool                  
    status: str                           
    report_image_url: str
    report_pdf_url: str
    report_uploaded_at: datetime