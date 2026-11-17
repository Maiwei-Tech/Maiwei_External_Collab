"""DISC 测评数据模型。

与考试模块(exam.models)并行、独立 —— DISC 无对错判卷、按维度累加,故不复用
exam_* 表(那带 correct_key / is_correct / single_choice 语义)。
"""
from sqlalchemy import (
    Column, Integer, String, DateTime, ForeignKey, JSON, CHAR
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base


class DiscAttempt(Base):
    __tablename__ = "disc_attempts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    candidate_name = Column(String(50), nullable=False)
    candidate_phone = Column(String(20), nullable=False, index=True)
    token = Column(String(64), nullable=False, unique=True)
    started_at = Column(DateTime, server_default=func.now())
    submitted_at = Column(DateTime, nullable=True)
    duration_seconds = Column(Integer, nullable=True)
    
    score_d = Column(Integer, nullable=True)        
    score_i = Column(Integer, nullable=True)
    score_s = Column(Integer, nullable=True)
    score_c = Column(Integer, nullable=True)
    primary_type = Column(CHAR(1), nullable=True)    
    secondary_type = Column(CHAR(1), nullable=True)  
    status = Column(String(20), nullable=False, default="in_progress")  
    ip = Column(String(45), nullable=True)
    user_agent = Column(String(255), nullable=True)

    answers = relationship("DiscAnswer", back_populates="attempt", cascade="all, delete-orphan")


class DiscAnswer(Base):
    __tablename__ = "disc_answers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    attempt_id = Column(Integer, ForeignKey("disc_attempts.id", ondelete="CASCADE"), nullable=False)
    group_no = Column(Integer, nullable=False)   
    
    
    
    values = Column(JSON, nullable=False)        
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    attempt = relationship("DiscAttempt", back_populates="answers")
