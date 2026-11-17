"""MBTI 测评数据模型。

与 [`disc.models`](../disc/models.py) / [`exam.models`](../exam/models.py) 并行、独立 ——
本量表是双极 5 档李克特、四条对立轴,既没有对错判卷(exam),也不是四个可同时高的
维度(disc),故不复用它们的表。

**员工与候选人共用一张 attempts 表**,靠 `user_id` 是否为空区分:

    user_id 有值 -> 登录员工(candidate_name 为提交时的姓名快照,phone 为空)
    user_id 为空 -> 候选人公开链接(name + phone 自填)

这样 HR 记录页一个列表 + 来源筛选就够,团队分布直接按 user_id 聚合,不必维护两套
表 / 两套端点 / 两套页面。
"""
from sqlalchemy import (
    Column, Integer, String, DateTime, ForeignKey, CHAR, UniqueConstraint, Index
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base


class MbtiAttempt(Base):
    __tablename__ = "mbti_attempts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    
    
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    candidate_name = Column(String(50), nullable=False)
    candidate_phone = Column(String(20), nullable=True, index=True)
    token = Column(String(64), nullable=False, unique=True)
    started_at = Column(DateTime, server_default=func.now())
    submitted_at = Column(DateTime, nullable=True)
    duration_seconds = Column(Integer, nullable=True)
    
    
    score_ie = Column(Integer, nullable=True)   
    score_sn = Column(Integer, nullable=True)   
    score_ft = Column(Integer, nullable=True)   
    score_jp = Column(Integer, nullable=True)   
    type_code = Column(CHAR(4), nullable=True)  
    status = Column(String(20), nullable=False, default="in_progress")  
    ip = Column(String(45), nullable=True)
    user_agent = Column(String(255), nullable=True)

    answers = relationship("MbtiAnswer", back_populates="attempt", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_mbti_attempts_type_code", "type_code"),
    )


class MbtiAnswer(Base):
    __tablename__ = "mbti_answers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    attempt_id = Column(Integer, ForeignKey("mbti_attempts.id", ondelete="CASCADE"), nullable=False)
    item_no = Column(Integer, nullable=False)   
    value = Column(Integer, nullable=False)     
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    attempt = relationship("MbtiAttempt", back_populates="answers")

    __table_args__ = (
        UniqueConstraint("attempt_id", "item_no", name="uq_mbti_answer_item"),
    )
