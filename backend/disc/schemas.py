"""DISC 测评 Pydantic schemas。"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel




class DiscStartRequest(BaseModel):
    name: str
    phone: str


class DiscGroupItem(BaseModel):
    zh: str
    en: str


class DiscGroup(BaseModel):
    no: int
    items: list[DiscGroupItem]


class DiscPick(BaseModel):
    most: Optional[int] = None                 
    least: Optional[int] = None                


class DiscStartResponse(BaseModel):
    attempt_id: int
    token: str
    groups: list[DiscGroup]
    saved_answers: dict[int, DiscPick] = {}    
    status: str


class DiscAnswerPayload(BaseModel):
    group_no: int
    most: Optional[int] = None                 
    least: Optional[int] = None                


class DiscResultResponse(BaseModel):
    attempt_id: int
    candidate_name: str
    submitted_at: Optional[datetime] = None
    duration_seconds: Optional[int] = None
    scores: dict[str, int]                     
    primary: Optional[str] = None
    secondary: Optional[str] = None
    status: str
