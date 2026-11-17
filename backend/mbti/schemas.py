"""MBTI 测评 Pydantic schemas。"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel




class MbtiPole(BaseModel):
    zh: str
    en: str


class MbtiItem(BaseModel):
    """下发给作答页的一题 —— 只有题号与左右词,**没有维度**。"""
    no: int
    left: MbtiPole
    right: MbtiPole




class MbtiStartRequest(BaseModel):
    """候选人公开入口用;员工端 `/my/start` 无请求体(姓名取自登录态)。"""
    name: str
    phone: str


class MbtiStartResponse(BaseModel):
    attempt_id: int
    token: str
    items: list[MbtiItem]
    saved_answers: dict[int, int] = {}   
    status: str


class MbtiAnswerPayload(BaseModel):
    item_no: int
    value: int                           




class MbtiResultResponse(BaseModel):
    attempt_id: int
    candidate_name: str
    submitted_at: Optional[datetime] = None
    duration_seconds: Optional[int] = None
    
    raw: dict[str, int]
    
    letters: dict[str, str]
    type_code: Optional[str] = None      
    
    percentages: dict[str, int]
    
    borderline: dict[str, bool]
    status: str


class MbtiAttemptBrief(BaseModel):
    """「我的历史」列表项。"""
    attempt_id: int
    type_code: Optional[str] = None
    submitted_at: Optional[datetime] = None
    duration_seconds: Optional[int] = None
    status: str
