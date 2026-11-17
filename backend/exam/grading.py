"""共享判分编排:等权分值、两桶(规则/AI)、交卷/结算状态机。router 与后台 AI 任务共用。"""
from __future__ import annotations

from datetime import datetime
import math
from types import SimpleNamespace
from typing import Optional

from sqlalchemy.orm import Session

from exam.models import ExamQuestion, ExamAnswer, ExamAttempt, ExamConfig, ExamPaper, ExamGradeEvent
from exam import scoring
from exam import papers as papers_svc
from exam import snapshots


def paper_for_attempt(db: Session, attempt: ExamAttempt):
    """试卷→默认卷→全局 ExamConfig(鸭子类型),永不 None。"""
    snapshot = attempt.content_snapshot
    if isinstance(snapshot, dict) and isinstance(snapshot.get("paper"), dict):
        paper = snapshot["paper"]
        questions = snapshot.get("questions") or {}
        return SimpleNamespace(
            id=paper.get("id", attempt.paper_id),
            name=paper.get("name") or "",
            duration_minutes=int(paper.get("duration_minutes") or 40),
            total_score=sum(float(item.get("score") or 0) for item in questions.values()),
        )
    if attempt.paper_id:
        p = db.query(ExamPaper).filter(ExamPaper.id == attempt.paper_id).first()
        if p:
            return p
    p = papers_svc.get_default_paper(db)
    if p:
        return p
    cfg = db.query(ExamConfig).filter(ExamConfig.id == 1).first()
    if not cfg:
        cfg = ExamConfig(id=1, duration_minutes=40, per_section_count={}, total_score=100)
        db.add(cfg); db.commit(); db.refresh(cfg)
    return cfg


def _qmap(db: Session, attempt: ExamAttempt) -> dict:
    return snapshots.question_map_for_attempt(db, attempt)


def _canonical_answer_rank(answer: ExamAnswer, question) -> tuple[int, int]:
    if question.type not in scoring.AI_TYPES:
        return 0, int(answer.id or 0)
    if answer.manual_score is not None:
        status_rank = 4
    elif answer.ai_status == "graded":
        status_rank = 3
    elif answer.ai_status == "pending":
        status_rank = 2
    elif answer.ai_status == "failed":
        status_rank = 1
    else:
        status_rank = 0
    return status_rank, int(answer.id or 0)


def canonical_answer_map(attempt: ExamAttempt, qmap: dict) -> dict[int, ExamAnswer]:
    """Select one stable business answer per question without mutating duplicate rows."""
    result: dict[int, ExamAnswer] = {}
    for answer in attempt.answers:
        question = qmap.get(answer.question_id)
        if question is None:
            continue
        current = result.get(answer.question_id)
        if current is None or _canonical_answer_rank(answer, question) > _canonical_answer_rank(current, question):
            result[answer.question_id] = answer
    return result


def ai_status_counts(db: Session, attempt: ExamAttempt) -> tuple[int, int]:
    """Return pending/uninitialized and permanently failed canonical AI answer counts."""
    qmap = _qmap(db, attempt)
    pending = 0
    failed = 0
    for answer in canonical_answer_map(attempt, qmap).values():
        question = qmap.get(answer.question_id)
        if not question or question.type not in scoring.AI_TYPES or answer.manual_score is not None:
            continue
        if answer.ai_status == "failed":
            failed += 1
        elif answer.ai_status != "graded":
            pending += 1
    return pending, failed


def per_question_score(db: Session, attempt: ExamAttempt) -> float:
    n_total = len(attempt.question_order or [])
    if n_total == 0:
        return 0.0
    return _legacy_total_score(db, attempt) / n_total


def _legacy_total_score(db: Session, attempt: ExamAttempt) -> float:
    snapshot = attempt.content_snapshot
    paper_snapshot = snapshot.get("paper") if isinstance(snapshot, dict) else None
    frozen_total = paper_snapshot.get("total_score") if isinstance(paper_snapshot, dict) else None
    if frozen_total is not None and not isinstance(frozen_total, bool):
        try:
            total = float(frozen_total)
            if math.isfinite(total) and total >= 0:
                return total
        except (TypeError, ValueError):
            pass
    if attempt.paper_id:
        paper = db.query(ExamPaper).filter(ExamPaper.id == attempt.paper_id).first()
        if paper:
            return float(paper.total_score or 0)
    return float(getattr(paper_for_attempt(db, attempt), "total_score", 0) or 0)


def question_score_for_attempt(db: Session, attempt: ExamAttempt, question_id: int) -> float:
    """优先读取分值快照；缺少 question_scores 时，即使有内容快照也按旧规则等权分摊。"""
    score_snapshot = attempt.question_scores
    if isinstance(score_snapshot, dict):
        value = score_snapshot.get(str(question_id), score_snapshot.get(question_id))
        if value is not None:
            return max(0.0, float(value))
    return per_question_score(db, attempt)


def question_miss_score_for_attempt(db: Session, attempt: ExamAttempt, question_id: int) -> Optional[float]:
    """多选题「漏选得分」冻结值;未配置返回 None(不启用部分分,漏选按 0 计)。"""
    snapshot = attempt.question_miss_scores
    if isinstance(snapshot, dict):
        value = snapshot.get(str(question_id), snapshot.get(question_id))
        if value is not None:
            return max(0.0, float(value))
    return None


def record_grade_event(
    db: Session,
    answer: ExamAnswer,
    *,
    source: str,
    score: Optional[int],
    comment: Optional[str],
    detail: Optional[dict],
    actor_id: Optional[int] = None,
) -> ExamGradeEvent:
    if answer.id is None:
        db.flush()
    event = ExamGradeEvent(
        attempt_id=answer.attempt_id,
        answer_id=answer.id,
        question_id=answer.question_id,
        actor_id=actor_id,
        source=source,
        score=score,
        comment=comment,
        detail=detail,
    )
    db.add(event)
    return event


def attempt_total_score(db: Session, attempt: ExamAttempt) -> float:
    """新规则卷以快照合计为满分，历史记录仍使用试卷满分。"""
    if isinstance(attempt.question_scores, dict):
        return sum(
            question_score_for_attempt(db, attempt, question_id)
            for question_id in (attempt.question_order or [])
        )
    return _legacy_total_score(db, attempt)


def calc_totals_by_bucket(db: Session, attempt: ExamAttempt) -> tuple[int, int]:
    qmap = _qmap(db, attempt)
    rule_total = 0.0
    ai_total = 0.0
    for question_id in attempt.question_order or []:
        question = qmap.get(question_id)
        if not question:
            continue
        if question.type in scoring.RULE_TYPES:
            rule_total += question_score_for_attempt(db, attempt, question_id)
        elif question.type in scoring.AI_TYPES:
            ai_total += question_score_for_attempt(db, attempt, question_id)
    return int(round(rule_total)), int(round(ai_total))


def grade_rule_and_mark_ai_pending(db: Session, attempt: ExamAttempt) -> None:
    """判规则题(单选/多选,即时)→ score_objective;AI 题(填空/主观)标 pending(缺则建行)。"""
    qmap = _qmap(db, attempt)
    option_orders = attempt.option_orders or {}
    answer_map = canonical_answer_map(attempt, qmap)
    objective_score = 0.0
    for qid in attempt.question_order or []:
        q = qmap.get(qid)
        if not q:
            continue
        a = answer_map.get(qid)
        order = option_orders.get(str(qid)) or option_orders.get(qid) or []
        if q.type in scoring.AI_TYPES:
            if a is None:
                a = ExamAnswer(question_id=qid)
                attempt.answers.append(a); answer_map[qid] = a
            
            if a.ai_status not in ("graded",):
                a.ai_status = "pending"
            continue
        
        if a is None:
            attempt.answers.append(ExamAnswer(question_id=qid, is_correct=False, rule_score=0))
            continue
        full_score = question_score_for_attempt(db, attempt, qid)
        if q.type == "multi_choice":
            real = scoring.map_displayed_keys_to_real(a.answer_keys or [], q.options or [], order)
            state = scoring.classify_multi_choice(real, q.correct_keys)
            if state == "full":
                earned = full_score
            elif state == "partial":
                miss = question_miss_score_for_attempt(db, attempt, qid)
                earned = min(float(miss), full_score) if miss is not None else 0.0
            else:
                earned = 0.0
            a.is_correct = state == "full"
        else:  
            real_key = scoring.map_displayed_key_to_real(a.answer_key, q.options or [], order)
            ok = bool(scoring.auto_grade_objective(real_key, q.correct_key))
            a.is_correct = ok
            earned = full_score if ok else 0.0
        a.rule_score = int(round(earned))
        objective_score += earned
    attempt.score_objective = int(round(objective_score))


def _has_pending_ai(db: Session, attempt: ExamAttempt) -> bool:
    pending, failed = ai_status_counts(db, attempt)
    return pending > 0 or failed > 0


def recompute_grading_state(db: Session, attempt: ExamAttempt, *, finalize_at: Optional[datetime] = None) -> None:
    """AI 全判完(无 pending/failed)→ 汇总 score_subjective/total + graded;否则留 submitted。"""
    if _has_pending_ai(db, attempt):
        attempt.status = "submitted"
        return
    qmap = _qmap(db, attempt)
    ai_sum = 0.0
    for a in canonical_answer_map(attempt, qmap).values():
        q = qmap.get(a.question_id)
        if q and q.type in scoring.AI_TYPES:
            eff = a.manual_score if a.manual_score is not None else (a.ai_score or 0)
            ai_sum += eff
    attempt.score_subjective = int(round(ai_sum))
    attempt.score_total = int(attempt.score_objective or 0) + int(attempt.score_subjective or 0)
    
    max_total = int(round(attempt_total_score(db, attempt)))
    if max_total:
        attempt.score_total = min(attempt.score_total, max_total)
        attempt.score_subjective = min(int(attempt.score_subjective or 0),
                                       max(0, max_total - int(attempt.score_objective or 0)))
    attempt.status = "graded"
    attempt.graded_at = finalize_at or datetime.now()


def finalize_attempt(db: Session, attempt: ExamAttempt, *, submitted_at: Optional[datetime] = None) -> None:
    """交卷/超时/作弊共用:判规则题即时 + AI 题标 pending + 结算状态。"""
    grade_rule_and_mark_ai_pending(db, attempt)
    finalize_at = submitted_at or datetime.now()
    attempt.submitted_at = finalize_at
    if attempt.started_at:
        attempt.duration_seconds = int((finalize_at - attempt.started_at).total_seconds())
    recompute_grading_state(db, attempt, finalize_at=finalize_at)
