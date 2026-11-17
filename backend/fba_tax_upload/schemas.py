from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class UploadRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    uploader: str
    filename: str
    size_bytes: int
    status: Literal["saving", "success", "failed"]
    message: str
    created_at: datetime
    finished_at: datetime | None


class UploadResults(BaseModel):
    results: list[UploadRecord]


class UploadHistory(BaseModel):
    items: list[UploadRecord]
    total: int


class UploadMeta(BaseModel):
    destination: str
    max_files: int
    max_file_bytes: int