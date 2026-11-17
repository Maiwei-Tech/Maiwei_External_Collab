"""员工侧登录态端点(`/api/exam/my/*`,门户 JWT 鉴权 —— 设计 §7.1)。

所有资源查询在 SQL 层直接带 `user_id == current_user.id`;非本人一律 404,不用 403
暴露资源存在(设计 §10)。资格冲突(assignment_canceled / assignment_expired / ...)
统一 409 + `detail.code`,`code` 取自 `attempt_service.EligibilityError` /
`assignments.eligibility()` 已经产出的稳定字符串(设计 §7.3)。

不 import 候选人 HTTP handler 本身;但复用 `router.py` 里已抽出的纯函数
(`_build_questions_view` / `_save_answer_core`)—— 这与 `admin_router.py` 现有的
`from exam.router import _finalize_attempt_if_expired` 是同一种既有模式。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from exam import assignments as assignments_svc
from exam import attempt_service
from exam import grading
from exam import snapshots
from exam.models import ExamAssignment, ExamAttempt
from exam.review import build_attempt_review
from exam.router import _build_questions_view, _save_answer_core
from exam.schemas import AnswerPayload, CheatEventResponse, EmployeeAttemptStartResponse, SubmitResponse

router = APIRouter(prefix="/api/exam/my", tags=["员工在职考试"])


_TERMINAL_STATUSES = {"passed", "completed", "failed_final", "expired", "canceled"}

_CONFLICT_MESSAGES = {
    "assignment_canceled": "该考试已被取消",
    "assignment_expired": "已超过截止时间,无法开始新的考试",
    "paper_inactive": "试卷已停用,请联系管理员",
    "paper_pool_insufficient": "题库不足,无法生成考卷,请联系管理员",
    "attempts_exhausted": "已用完全部考试次数",
    "retake_not_ready": "距离上次交卷还未到可重考时间",
    "attempt_already_submitted": "该次答卷已提交,无法继续作答",
}


def _eligibility_conflict(code: str, next_attempt_at: Optional[datetime] = None) -> HTTPException:
    detail = {"code": code, "message": _CONFLICT_MESSAGES.get(code, code)}
    if next_attempt_at is not None:
        detail["next_attempt_at"] = next_attempt_at.isoformat()
    return HTTPException(409, detail=detail)


def _not_found() -> HTTPException:
    return HTTPException(404, "考试记录不存在")




def _get_owned_assignment(db: Session, assignment_id: int, user: User) -> Optional[ExamAssignment]:
    return (
        db.query(ExamAssignment)
        .filter(ExamAssignment.id == assignment_id, ExamAssignment.user_id == user.id)
        .first()
    )


def _get_owned_attempt(db: Session, attempt_id: int, user: User, *, for_update: bool = False) -> Optional[ExamAttempt]:
    q = db.query(ExamAttempt).filter(ExamAttempt.id == attempt_id, ExamAttempt.user_id == user.id)
    if for_update:
        q = q.with_for_update()
    return q.first()




def _serialize_assignment(db: Session, assignment: ExamAssignment) -> dict:
    from exam.models import ExamPaper

    batch = assignment.batch
    policy = batch.policy_snapshot or {}
    paper_row = db.query(ExamPaper.name).filter(ExamPaper.id == batch.paper_id).first()
    status = assignments_svc.assignment_status(db, assignment)
    return {
        "assignment_id": assignment.id,
        "batch_id": batch.id,
        "paper_id": batch.paper_id,
        "paper_name": paper_row[0] if paper_row else "",
        "due_at": batch.due_at,
        "duration_minutes": policy.get("duration_minutes"),
        "total_score": policy.get("total_score"),
        "pass_score": policy.get("pass_score"),
        "max_attempts": policy.get("max_attempts"),
        "retake_interval_days": policy.get("retake_interval_days"),
        "score_rule": policy.get("score_rule"),
        "anti_cheat_level": policy.get("anti_cheat_level"),
        **status,
    }


def _serialize_attempt_summary(attempt: ExamAttempt) -> dict:
    paper_name = ((attempt.content_snapshot or {}).get("paper") or {}).get("name", "")
    return {
        "attempt_id": attempt.id,
        "assignment_id": attempt.assignment_id,
        "paper_id": attempt.paper_id,
        "paper_name": paper_name,
        "attempt_no": attempt.attempt_no,
        "started_at": attempt.started_at,
        "submitted_at": attempt.submitted_at,
        "duration_seconds": attempt.duration_seconds,
        "score_objective": attempt.score_objective,
        "score_subjective": attempt.score_subjective,
        "score_total": attempt.score_total,
        "status": attempt.status,
    }


def _attempt_view(db: Session, assignment: ExamAssignment, attempt: ExamAttempt) -> EmployeeAttemptStartResponse:
    """开考/续答共用的题面响应组装(题目视图不含正确答案 —— 设计 §7.1)。"""
    deadline = assignments_svc.effective_deadline(assignment, attempt)
    obj_total, sub_total = grading.calc_totals_by_bucket(db, attempt)
    saved = {}
    for a in attempt.answers:
        saved[a.question_id] = {
            "answer_key": a.answer_key,
            "answer_text": a.answer_text,
            "answer_keys": a.answer_keys,
            "answer_blanks": a.answer_blanks,
        }
    labels, _ordered = snapshots.section_meta_for_attempt(db, attempt)
    level, threshold = attempt_service.anti_cheat_config(attempt)
    policy = assignment.batch.policy_snapshot or {}

    return EmployeeAttemptStartResponse(
        attempt_id=attempt.id,
        assignment_id=assignment.id,
        attempt_no=attempt.attempt_no,
        deadline_at=deadline,
        duration_minutes=int(policy.get("duration_minutes") or 0),
        total_score=obj_total + sub_total,
        questions=_build_questions_view(attempt, db),
        saved_answers=saved,
        section_labels=labels,
        cheating_count=int(attempt.cheating_count or 0),
        is_cheating=bool(attempt.is_cheating or False),
        cheating_threshold=threshold,
        anti_cheat_level=level,
        status=attempt.status,
    )


def _cheat_event_response(attempt: ExamAttempt, threshold: int) -> CheatEventResponse:
    return CheatEventResponse(
        cheating_count=int(attempt.cheating_count or 0),
        cheating_threshold=threshold,
        is_cheating=bool(attempt.is_cheating or False),
        status=attempt.status,
    )




@router.get("/assignments")
def list_my_assignments(
    scope: str = "all",
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if scope not in ("pending", "history", "all"):
        raise HTTPException(422, "scope 必须是 pending/history/all 之一")
    rows = (
        db.query(ExamAssignment)
        .filter(ExamAssignment.user_id == current_user.id)
        .order_by(ExamAssignment.id.desc())
        .all()
    )
    items = [_serialize_assignment(db, a) for a in rows]
    if scope == "pending":
        items = [it for it in items if it["status"] not in _TERMINAL_STATUSES]
    elif scope == "history":
        items = [it for it in items if it["status"] in _TERMINAL_STATUSES]
    return items




@router.get("/assignments/{assignment_id}")
def get_my_assignment(
    assignment_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    assignment = _get_owned_assignment(db, assignment_id, current_user)
    if assignment is None:
        raise _not_found()
    attempts = (
        db.query(ExamAttempt)
        .filter(ExamAttempt.assignment_id == assignment.id)
        .order_by(ExamAttempt.attempt_no.asc(), ExamAttempt.id.asc())
        .all()
    )
    data = _serialize_assignment(db, assignment)
    data["attempts"] = [_serialize_attempt_summary(a) for a in attempts]
    return data




@router.post("/assignments/{assignment_id}/start", response_model=EmployeeAttemptStartResponse)
def start_my_exam(
    assignment_id: int,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    assignment = _get_owned_assignment(db, assignment_id, current_user)
    if assignment is None:
        raise _not_found()

    try:
        attempt = attempt_service.start_or_resume(db, assignment, current_user)
    except attempt_service.EligibilityError as exc:
        if exc.code == "not_found":
            raise _not_found()
        raise _eligibility_conflict(exc.code, exc.next_attempt_at)

    
    
    
    if attempt.ip is None and attempt.user_agent is None:
        attempt.ip = request.client.host if request.client else None
        attempt.user_agent = (request.headers.get("user-agent") or "")[:255]
        db.commit()
        db.refresh(attempt)

    return _attempt_view(db, assignment, attempt)




@router.get("/attempts")
def list_my_attempts(
    paper_id: Optional[int] = None,
    assignment_id: Optional[int] = None,
    status: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    
    
    
    
    
    
    
    
    
    
    q = db.query(ExamAttempt).filter(ExamAttempt.user_id == current_user.id)
    if paper_id is not None:
        q = q.filter(ExamAttempt.paper_id == paper_id)
    if assignment_id is not None:
        q = q.filter(ExamAttempt.assignment_id == assignment_id)
    if status is not None:
        q = q.filter(ExamAttempt.status == status)
    rows = q.order_by(ExamAttempt.id.desc()).limit(200).all()
    return [_serialize_attempt_summary(a) for a in rows]




@router.get("/attempts/{attempt_id}", response_model=EmployeeAttemptStartResponse)
def get_my_attempt(
    attempt_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    attempt = _get_owned_attempt(db, attempt_id, current_user)
    if attempt is None:
        raise _not_found()
    assignment = _get_owned_assignment(db, attempt.assignment_id, current_user) if attempt.assignment_id else None
    if assignment is None:
        raise _not_found()

    attempt_service.finalize_if_expired(db, assignment, attempt)
    if attempt.status != "in_progress":
        raise _eligibility_conflict("attempt_already_submitted")

    return _attempt_view(db, assignment, attempt)




@router.post("/attempts/{attempt_id}/answer")
def save_my_answer(
    attempt_id: int,
    payload: AnswerPayload,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    attempt = _get_owned_attempt(db, attempt_id, current_user, for_update=True)
    if attempt is None:
        raise _not_found()
    if attempt.status != "in_progress":
        raise _eligibility_conflict("attempt_already_submitted")

    assignment = _get_owned_assignment(db, attempt.assignment_id, current_user) if attempt.assignment_id else None
    if assignment is None:
        raise _not_found()

    deadline = assignments_svc.effective_deadline(assignment, attempt)
    if datetime.now() > deadline + timedelta(seconds=10):
        raise HTTPException(400, "答题时间已结束")

    _save_answer_core(db, attempt, payload)
    return {"success": True}




@router.post("/attempts/{attempt_id}/cheating-event", response_model=CheatEventResponse)
def report_my_cheating_event(
    attempt_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    attempt = _get_owned_attempt(db, attempt_id, current_user)
    if attempt is None:
        raise _not_found()
    assignment = _get_owned_assignment(db, attempt.assignment_id, current_user) if attempt.assignment_id else None
    if assignment is None:
        raise _not_found()

    level, threshold = attempt_service.anti_cheat_config(attempt)

    if attempt.status != "in_progress":
        return _cheat_event_response(attempt, threshold)

    if attempt_service.finalize_if_expired(db, assignment, attempt):
        return _cheat_event_response(attempt, threshold)

    if level == "off":
        
        return _cheat_event_response(attempt, threshold)

    attempt.cheating_count = int(attempt.cheating_count or 0) + 1
    if level == "strict" and attempt.cheating_count >= threshold and not attempt.is_cheating:
        attempt.is_cheating = True
        attempt.cheating_at = datetime.now()
        grading.finalize_attempt(db, attempt)
    
    db.commit()
    db.refresh(attempt)

    return _cheat_event_response(attempt, threshold)




@router.post("/attempts/{attempt_id}/submit", response_model=SubmitResponse)
def submit_my_exam(
    attempt_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    attempt = _get_owned_attempt(db, attempt_id, current_user)
    if attempt is None:
        raise _not_found()
    assignment = _get_owned_assignment(db, attempt.assignment_id, current_user) if attempt.assignment_id else None
    if assignment is None:
        raise _not_found()

    
    
    
    attempt_service.finalize_if_expired(db, assignment, attempt)
    attempt_service.submit(db, attempt)  
    obj_total, sub_total = grading.calc_totals_by_bucket(db, attempt)
    return SubmitResponse(
        score_objective=attempt.score_objective or 0,
        total_objective=obj_total,
        score_subjective=attempt.score_subjective,
        total_subjective=sub_total,
        has_subjective=sub_total > 0,
        status=attempt.status,
    )




@router.get("/attempts/{attempt_id}/review")
def review_my_attempt(
    attempt_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    attempt = _get_owned_attempt(db, attempt_id, current_user)
    if attempt is None:
        raise _not_found()
    if attempt.status == "in_progress":
        raise HTTPException(400, "考试进行中,交卷后才能查看复盘")

    return build_attempt_review(db, attempt)
