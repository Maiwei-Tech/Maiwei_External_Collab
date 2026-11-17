from pydantic import BaseModel
from typing import Literal


class TicketResponse(BaseModel):
    assertion: str
    expires_in: int = 60


class StatusResponse(BaseModel):
    ready: bool
    mode: Literal["legacy", "api"] = "legacy"
    can_view_records: bool = False
