from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Optional, List, Dict, Any
from datetime import datetime




class ExamStartRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=50)
    phone: str = Field(..., min_length=5, max_length=20)
    code: Optional[str] = None   


class QuestionForCandidate(BaseModel):
    id: int
    section: str
    section_no: int
    type: str
    title: str
    options: Optional[List[Dict[str, Any]]] = None  
    title_image_url: Optional[str] = None
    score: int
    blanks_count: Optional[int] = None  


class ExamStartResponse(BaseModel):
    attempt_id: int
    token: str
    deadline_at: datetime
    duration_minutes: int
    total_score: int
    questions: List[QuestionForCandidate]
    saved_answers: Dict[int, Dict[str, Any]] = {}  
    
    section_labels: Dict[str, str] = {}
    
    cheating_count: int = 0
    is_cheating: bool = False
    cheating_threshold: int = 3
    status: str = "in_progress"


class EmployeeAttemptStartResponse(BaseModel):
    """员工端开考/续答的题面响应(设计 §7.1)。不含 candidate token —— 员工身份只认门户 JWT。"""
    attempt_id: int
    assignment_id: int
    attempt_no: Optional[int] = None
    deadline_at: datetime          
    duration_minutes: int
    total_score: int
    questions: List[QuestionForCandidate]
    saved_answers: Dict[int, Dict[str, Any]] = {}
    section_labels: Dict[str, str] = {}
    cheating_count: int = 0
    is_cheating: bool = False
    cheating_threshold: int = 3
    anti_cheat_level: str = "strict"
    status: str = "in_progress"


class CheatEventResponse(BaseModel):
    cheating_count: int
    cheating_threshold: int
    is_cheating: bool
    status: str


class AnswerPayload(BaseModel):
    question_id: int
    answer_key: Optional[str] = None
    answer_text: Optional[str] = None
    answer_keys: Optional[List[str]] = None    
    answer_blanks: Optional[List[str]] = None  


class SubmitResponse(BaseModel):
    score_objective: int
    total_objective: int       
    score_subjective: Optional[int] = None
    total_subjective: int      
    has_subjective: bool
    status: str                


class ResultResponse(BaseModel):
    attempt_id: int
    candidate_name: str
    submitted_at: Optional[datetime]
    duration_seconds: Optional[int]
    score_objective: Optional[int]
    score_subjective: Optional[int]
    score_total: Optional[int]
    total_objective: int
    total_subjective: int
    status: str
    details: List[Dict[str, Any]] = []  
    
    section_labels: Dict[str, str] = {}
    section_order: List[str] = []




class AdminQuestionUpdate(BaseModel):
    
    
    section: Optional[str] = None
    title: Optional[str] = None
    options: Optional[List[Dict[str, Any]]] = None
    correct_key: Optional[str] = None
    correct_keys: Optional[List[str]] = None   
    blanks: Optional[List[str]] = None          
    reference_answer: Optional[str] = None
    rubric_items: Optional[List[Dict[str, Any]]] = None
    title_image_url: Optional[str] = None
    score: Optional[int] = None
    active: Optional[bool] = None
    type: Optional[str] = None


class AdminQuestionCreate(BaseModel):
    paper_id: int                       
    section: str
    
    section_no: Optional[int] = None
    type: str = "single_choice"
    title: str
    options: Optional[List[Dict[str, Any]]] = None
    correct_key: Optional[str] = None
    correct_keys: Optional[List[str]] = None   
    blanks: Optional[List[str]] = None          
    reference_answer: Optional[str] = None
    rubric_items: Optional[List[Dict[str, Any]]] = None
    title_image_url: Optional[str] = None
    score: int = 4
    active: bool = True


class AdminGradeItem(BaseModel):
    question_id: int
    manual_score: int
    reviewer_comment: Optional[str] = None


class ExamDrawRule(BaseModel):
    section: str = Field(..., min_length=1, max_length=50)
    type: str = Field(..., min_length=1, max_length=20)
    score: int = Field(..., ge=1)
    count: int = Field(..., ge=1)
    miss_score: Optional[int] = Field(None, ge=1)  

    @model_validator(mode="after")
    def _check_miss_score(self):
        if self.miss_score is not None:
            if self.type != "multi_choice":
                raise ValueError("漏选得分仅多选题可设")
            if self.miss_score >= self.score:
                raise ValueError("漏选得分必须小于该题满分")
        return self


class ExamConfigOut(BaseModel):
    duration_minutes: int
    per_section_count: Dict[str, int]
    total_score: int
    total_questions: int       
    score_per_question: float  
    pool_by_section: Dict[str, int]  
    draw_rules: List[ExamDrawRule] = []


class ExamConfigUpdate(BaseModel):
    duration_minutes: Optional[int] = Field(None, ge=1, le=300)
    per_section_count: Optional[Dict[str, int]] = None
    total_score: Optional[int] = Field(None, ge=1, le=1000)
    draw_rules: Optional[List[ExamDrawRule]] = None




class ExamSectionOut(BaseModel):
    id: int
    paper_id: int
    key: str
    label: str
    sort_order: int
    active: bool
    question_count: int = 0  
    total_question_count: int = 0  

    class Config:
        from_attributes = True


class ExamSectionMergeRequest(BaseModel):
    section_ids: list[int]
    label: str = Field(..., max_length=120)


class ExamSectionMergeOut(BaseModel):
    section: ExamSectionOut
    moved_question_count: int
    merged_rule_count: int


class ExamSectionCreate(BaseModel):
    label: str = Field(..., min_length=1, max_length=120)
    sort_order: Optional[int] = None  


class ExamSectionUpdate(BaseModel):
    label: Optional[str] = Field(None, min_length=1, max_length=120)
    sort_order: Optional[int] = None
    active: Optional[bool] = None


class ExamSectionReorder(BaseModel):
    
    ids: list[int]




class PaperOut(BaseModel):
    id: int
    name: str
    code: str
    duration_minutes: int
    total_score: int
    per_section_count: Dict[str, int]
    active: bool
    is_default: bool
    sort_order: int
    question_count: int = 0
    attempt_count: int = 0
    audience: str = "interview"
    pass_score: Optional[int] = None
    max_attempts: int = 1
    retake_interval_days: int = 0
    score_rule: str = "highest"
    anti_cheat_level: str = "strict"

    class Config:
        from_attributes = True


class PaperCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class PaperUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    duration_minutes: Optional[int] = Field(None, ge=1, le=300)
    total_score: Optional[int] = Field(None, ge=1, le=1000)
    per_section_count: Optional[Dict[str, int]] = None
    active: Optional[bool] = None
    is_default: Optional[bool] = None
    sort_order: Optional[int] = None
    audience: Optional[str] = None
    pass_score: Optional[int] = Field(None, ge=0)  
    max_attempts: Optional[int] = Field(None, ge=0)
    retake_interval_days: Optional[int] = Field(None, ge=0)
    score_rule: Optional[str] = None
    anti_cheat_level: Optional[str] = None

    @field_validator("audience")
    @classmethod
    def _check_audience(cls, v):
        if v is not None and v not in {"interview", "employee", "both"}:
            raise ValueError("audience 必须是 interview/employee/both 之一")
        return v

    @field_validator("score_rule")
    @classmethod
    def _check_score_rule(cls, v):
        if v is not None and v not in {"highest", "latest"}:
            raise ValueError("score_rule 必须是 highest/latest 之一")
        return v

    @field_validator("anti_cheat_level")
    @classmethod
    def _check_anti_cheat_level(cls, v):
        if v is not None and v not in {"strict", "lenient", "off"}:
            raise ValueError("anti_cheat_level 必须是 strict/lenient/off 之一")
        return v




class AssignmentBatchCreate(BaseModel):
    paper_id: int
    user_ids: List[int] = []
    department_ids: List[int] = []
    due_at: Optional[datetime] = None


class AssignmentBatchCreateOut(BaseModel):
    id: int
    paper_id: int
    due_at: Optional[datetime] = None
    status: str
    applicable_count: int          
    overlap_deduped_count: int     


class AssignmentUnfinishedUser(BaseModel):
    """同卷未完成的一名员工 —— 状态口径直接来自 assignments.assignment_status。"""
    user_id: int
    user_name: str
    assignment_id: int
    batch_id: int
    status: str                    
    due_at: Optional[datetime] = None   


class AssignmentBatchPreviewOut(BaseModel):
    """新建指派的只读预演结果(设计 §8.2:提交前显示展开人数/去重数/同卷未完成)。

    该端点不写任何行;展开为空返回 applicable_count=0(不是 400),
    前端据此把「0 人」和真正的错误(400 受众不符/停用、404 卷不存在)分开。
    """
    paper_id: int
    paper_name: str
    applicable_count: int          
    overlap_deduped_count: int     
    unfinished_same_paper_count: int          
    unfinished_same_paper: List[AssignmentUnfinishedUser]  


class AssignmentBatchMetrics(BaseModel):
    """批次看板聚合指标(设计 §6.7 统计口径)。"""
    applicable_count: int              
    started_count: int                 
    submitted_count: int               
    graded_count: int                  
    passed_count: Optional[int] = None   
    failed_count: Optional[int] = None   
    not_started_count: int             
    overdue_count: int                 
    completion_rate: Optional[float] = None  
    pass_rate: Optional[float] = None        


class AssignmentBatchListItem(BaseModel):
    id: int
    paper_id: int
    paper_name: str
    due_at: Optional[datetime] = None
    status: str
    created_at: Optional[datetime] = None
    assigned_by: Optional[int] = None
    
    target_summary: str = ""
    metrics: AssignmentBatchMetrics


class AssignmentRosterItem(BaseModel):
    """批次详情里的个人名单一行 —— 派生状态直接来自 assignments.assignment_status。"""
    assignment_id: int
    user_id: int
    user_name: str
    canceled: bool = False
    status: str
    can_start: bool
    can_resume: bool
    blocked_reason: Optional[str] = None
    next_attempt_at: Optional[datetime] = None
    attempts_used: int
    attempts_remaining: Optional[int] = None
    effective_score: Optional[int] = None
    passed: Optional[bool] = None


class AssignmentBatchDetailOut(BaseModel):
    id: int
    paper_id: int
    paper_name: str
    due_at: Optional[datetime] = None
    status: str
    created_at: Optional[datetime] = None
    assigned_by: Optional[int] = None
    target_summary: str = ""   
    metrics: AssignmentBatchMetrics
    roster: List[AssignmentRosterItem]


class AssignablePaperOption(BaseModel):
    id: int
    name: str
    audience: str


class EmployeeOption(BaseModel):
    id: int
    full_name: str
    username: str


class DepartmentOption(BaseModel):
    id: int
    name: str
    parent_id: Optional[int] = None


class AssignmentOptionsOut(BaseModel):
    papers: List[AssignablePaperOption]
    employees: List[EmployeeOption]
    departments: List[DepartmentOption]
