from sqlalchemy import (
    Column, Integer, String, Text, Boolean, DateTime, ForeignKey, JSON, CHAR, UniqueConstraint
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base


class ExamPaper(Base):
    """一套试卷 — 顶层容器。题目 / 配置 / 候选人入口 code 都归属某套卷。"""
    __tablename__ = "exam_papers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(120), nullable=False)
    code = Column(String(32), nullable=False, unique=True)  
    duration_minutes = Column(Integer, nullable=False, default=40)
    total_score = Column(Integer, nullable=False, default=100)
    per_section_count = Column(JSON, nullable=False, default=dict)  
    
    draw_rules = Column(JSON, nullable=False, default=list)
    active = Column(Boolean, nullable=False, default=True)          
    is_default = Column(Boolean, nullable=False, default=False)     
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, server_default=func.now())
    audience = Column(String(16), nullable=False, default="interview")   
    pass_score = Column(Integer, nullable=True)                          
    max_attempts = Column(Integer, nullable=False, default=1)            
    retake_interval_days = Column(Integer, nullable=False, default=0)
    score_rule = Column(String(16), nullable=False, default="highest")   
    anti_cheat_level = Column(String(16), nullable=False, default="strict")  
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class ExamQuestion(Base):
    __tablename__ = "exam_questions"
    __table_args__ = (
        UniqueConstraint("paper_id", "section", "section_no", name="uk_paper_section_no"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    
    paper_id = Column(Integer, ForeignKey("exam_papers.id", ondelete="CASCADE"), nullable=True, index=True)
    section = Column(String(20), nullable=False)
    section_no = Column(Integer, nullable=False)
    type = Column(String(20), nullable=False)        
    title = Column(Text, nullable=False)
    options = Column(JSON, nullable=True)             
    correct_key = Column(CHAR(1), nullable=True)
    reference_answer = Column(Text, nullable=True)
    rubric_items = Column(JSON, nullable=True)  
    title_image_url = Column(String(500), nullable=True)
    option_images = Column(JSON, nullable=True)
    correct_keys = Column(JSON, nullable=True)   
    blanks = Column(JSON, nullable=True)          
    score = Column(Integer, nullable=False, default=4)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class ExamAttempt(Base):
    __tablename__ = "exam_attempts"
    __table_args__ = (
        UniqueConstraint("assignment_id", "attempt_no", name="uk_assignment_attempt_no"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    candidate_name = Column(String(50), nullable=False)
    candidate_phone = Column(String(20), nullable=True, index=True)   
    token = Column(String(64), nullable=False, unique=True)
    paper_id = Column(Integer, ForeignKey("exam_papers.id", ondelete="SET NULL"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    source = Column(String(16), nullable=False, default="interview")  
    assignment_id = Column(Integer, ForeignKey("exam_assignments.id", ondelete="SET NULL"), nullable=True, index=True)
    attempt_no = Column(Integer, nullable=True)   
    question_order = Column(JSON, nullable=False)        
    content_snapshot = Column(JSON, nullable=True)
    
    question_scores = Column(JSON, nullable=True)
    
    question_miss_scores = Column(JSON, nullable=True)
    option_orders = Column(JSON, nullable=False)          
    started_at = Column(DateTime, server_default=func.now())
    submitted_at = Column(DateTime, nullable=True)
    duration_seconds = Column(Integer, nullable=True)
    score_objective = Column(Integer, nullable=True)
    score_subjective = Column(Integer, nullable=True)
    score_total = Column(Integer, nullable=True)
    status = Column(String(20), nullable=False, default="in_progress")  
    graded_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    graded_at = Column(DateTime, nullable=True)
    ip = Column(String(45), nullable=True)
    user_agent = Column(String(255), nullable=True)
    
    cheating_count = Column(Integer, nullable=False, default=0)   
    is_cheating = Column(Boolean, nullable=False, default=False)  
    cheating_at = Column(DateTime, nullable=True)                  

    answers = relationship("ExamAnswer", back_populates="attempt", cascade="all, delete-orphan")


class ExamConfig(Base):
    """全局考试配置(单行,id=1)。"""
    __tablename__ = "exam_config"

    id = Column(Integer, primary_key=True, default=1)
    duration_minutes = Column(Integer, nullable=False, default=40)
    per_section_count = Column(JSON, nullable=False)  
    total_score = Column(Integer, nullable=False, default=100)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class ExamSection(Base):
    """题库分组元数据。

    `key` 跟 `ExamQuestion.section` 列对应 — 老数据是 hardcode 的英文 slug
    (verbal/logic/quant/definition/data_analysis),新建分组的 key 由后端
    自动生成 `s_<short uuid>`,admin 只填中文 `label`。

    删 section 走强约束:`exam_questions` 里仍有题挂在这个 key 上时不允许删,
    要求 admin 先把题删光(或挪走)。`active=False` 是软停用,候选人抽题时
    跳过此 section,但题目和配置都保留。
    """
    __tablename__ = "exam_sections"

    id = Column(Integer, primary_key=True, autoincrement=True)
    
    paper_id = Column(
        Integer,
        ForeignKey("exam_papers.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    key = Column(String(50), unique=True, nullable=False)   
    label = Column(String(120), nullable=False)              
    sort_order = Column(Integer, nullable=False, default=0)  
    active = Column(Boolean, nullable=False, default=True)   
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class ExamAnswer(Base):
    __tablename__ = "exam_answers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    attempt_id = Column(Integer, ForeignKey("exam_attempts.id", ondelete="CASCADE"), nullable=False)
    question_id = Column(Integer, ForeignKey("exam_questions.id", ondelete="CASCADE"), nullable=False)
    answer_key = Column(CHAR(1), nullable=True)
    answer_text = Column(Text, nullable=True)
    answer_keys = Column(JSON, nullable=True)     
    answer_blanks = Column(JSON, nullable=True)   
    ai_score = Column(Integer, nullable=True)     
    ai_feedback = Column(Text, nullable=True)     
    ai_status = Column(String(16), nullable=True) 
    ai_attempts = Column(Integer, nullable=False, default=0)  
    is_correct = Column(Boolean, nullable=True)
    rule_score = Column(Integer, nullable=True)   
    manual_score = Column(Integer, nullable=True)
    reviewer_comment = Column(Text, nullable=True)
    ai_detail = Column(JSON, nullable=True)       
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    attempt = relationship("ExamAttempt", back_populates="answers")
    question = relationship("ExamQuestion")


class ExamGradeEvent(Base):
    __tablename__ = "exam_grade_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    attempt_id = Column(Integer, ForeignKey("exam_attempts.id", ondelete="CASCADE"), nullable=False, index=True)
    answer_id = Column(Integer, ForeignKey("exam_answers.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id = Column(Integer, ForeignKey("exam_questions.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    source = Column(String(16), nullable=False)  
    score = Column(Integer, nullable=True)
    comment = Column(Text, nullable=True)
    detail = Column(JSON, nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)


class ExamAssignmentBatch(Base):
    __tablename__ = "exam_assignment_batches"
    id = Column(Integer, primary_key=True, autoincrement=True)
    paper_id = Column(Integer, ForeignKey("exam_papers.id", ondelete="RESTRICT"), nullable=False, index=True)
    due_at = Column(DateTime, nullable=True)
    target_snapshot = Column(JSON, nullable=False, default=dict)   
    policy_snapshot = Column(JSON, nullable=False, default=dict)   
    status = Column(String(16), nullable=False, default="active")  
    assigned_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
    canceled_at = Column(DateTime, nullable=True)
    canceled_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ExamAssignment(Base):
    __tablename__ = "exam_assignments"
    __table_args__ = (UniqueConstraint("batch_id", "user_id", name="uk_batch_user"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(Integer, ForeignKey("exam_assignment_batches.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime, server_default=func.now())
    canceled_at = Column(DateTime, nullable=True)
    canceled_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    batch = relationship("ExamAssignmentBatch")
