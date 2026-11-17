"""候选人侧公开端点(无需登录,凭 attempt token 鉴权)。"""
from datetime import datetime, timedelta
from typing import Optional
from secrets import token_urlsafe
from fastapi import APIRouter, Depends, HTTPException, Header, Request
from sqlalchemy.orm import Session

from database import get_db
from exam.models import ExamQuestion, ExamAttempt, ExamAnswer, ExamPaper
from exam.schemas import (
    ExamStartRequest, ExamStartResponse, QuestionForCandidate,
    AnswerPayload, SubmitResponse, ResultResponse, CheatEventResponse
)
from exam import scoring
from exam import papers as papers_svc
from exam import grading
from exam import snapshots
from exam import attempt_service
from exam.attempt_service import CHEATING_THRESHOLD, _load_section_meta

router = APIRouter(prefix="/api/exam", tags=["面试考试"])




def _public_paper_info(db: Session, paper: ExamPaper) -> dict:
    psc = dict(paper.per_section_count or {})
    labels, _ordered, active = _load_section_meta(db, paper.id)
    rules = list(paper.draw_rules or [])
    if rules:
        total_q, total_score = papers_svc.draw_rule_totals(rules)
        section_count = len({rule["section"] for rule in rules if int(rule.get("count") or 0) > 0})
    else:
        eff = {k: int(v or 0) for k, v in psc.items() if int(v or 0) > 0 and k in active}
        total_q = sum(eff.values())
        total_score = paper.total_score
        section_count = len(eff)
    spq = round(total_score / total_q, 2) if total_q else 0
    return {
        "paper_name": paper.name,
        "duration_minutes": paper.duration_minutes,
        "total_questions": total_q,
        "total_score": total_score,
        "score_per_question": spq,
        "section_count": section_count,
        "section_labels": labels,
    }



@router.get("/config")
def public_config(code: Optional[str] = None, db: Session = Depends(get_db)):
    paper = papers_svc.resolve_paper(db, code)
    if paper is None or paper.audience == "employee":
        raise HTTPException(404, "试卷不存在或链接无效")
    if not paper.active:
        raise HTTPException(403, "该试卷已停用")
    return _public_paper_info(db, paper)


@router.get("/paper/{code}")
def public_paper(code: str, db: Session = Depends(get_db)):
    paper = papers_svc.get_paper_by_code(db, code)
    if paper is None or paper.audience == "employee":
        raise HTTPException(404, "试卷不存在或链接无效")
    if not paper.active:
        raise HTTPException(403, "该试卷已停用")
    return _public_paper_info(db, paper)


def _verify_token(attempt: ExamAttempt, token: Optional[str]) -> None:
    if not token:
        raise HTTPException(401, "缺少 X-Exam-Token")
    if attempt.token != token:
        raise HTTPException(403, "Token 不匹配")


def _finalize_attempt_if_expired(attempt: ExamAttempt, db: Session) -> bool:
    """若答题时间已过且仍 in_progress,按已答内容自动判客观题并标记完成。
    返回 True 表示本次发生了自动结算。"""
    if attempt.status != "in_progress":
        return False
    cfg = grading.paper_for_attempt(db, attempt)
    if not attempt.started_at:
        return False
    deadline = attempt.started_at + timedelta(minutes=cfg.duration_minutes)
    if datetime.now() <= deadline:
        return False

    grading.finalize_attempt(db, attempt, submitted_at=deadline)
    db.commit()
    db.refresh(attempt)
    return True


def _build_questions_view(
    attempt: ExamAttempt, db: Session
) -> list[QuestionForCandidate]:
    """根据 attempt 的 question_order 和 option_orders,生成给候选人看的题目列表(已乱序)。"""
    qids = attempt.question_order or []
    qmap = snapshots.question_map_for_attempt(db, attempt)
    out: list[QuestionForCandidate] = []
    option_orders = attempt.option_orders or {}
    for qid in qids:
        q = qmap.get(qid)
        if not q:
            continue
        order = option_orders.get(str(qid)) or option_orders.get(qid) or []
        opts_clean = None
        blanks_count = None
        if q.type in ("single_choice", "multi_choice") and q.options and order:
            opts_view = scoring.shuffle_options_for_render(q.options, order)
            
            opts_clean = [{k: v for k, v in o.items() if not k.startswith("_")} for o in opts_view]
        elif q.type == "fill_blank":
            blanks_count = len(q.blanks or [])
        out.append(QuestionForCandidate(
            id=q.id,
            section=q.section,
            section_no=q.section_no,
            type=q.type,
            title=q.title,
            options=opts_clean,
            title_image_url=q.title_image_url,
            score=int(round(grading.question_score_for_attempt(db, attempt, q.id))),
            blanks_count=blanks_count,
        ))
    return out




@router.post("/start", response_model=ExamStartResponse)
def start_exam(
    payload: ExamStartRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """开始考试:按配置每个 section 随机抽 N 题,生成乱序题序 + 选项乱序,返回。"""
    name = payload.name.strip()
    phone = payload.phone.strip().replace(" ", "").replace("-", "")
    if not name or not phone:
        raise HTTPException(400, "姓名和手机号必填")

    cfg_paper = papers_svc.resolve_paper(db, payload.code)
    if cfg_paper is None or cfg_paper.audience == "employee":
        raise HTTPException(404, "试卷不存在或链接无效")
    if not cfg_paper.active:
        raise HTTPException(403, "该试卷已停用,请联系 HR")

    labels, ordered, active_keys = _load_section_meta(db, cfg_paper.id)
    try:
        selected_qs = papers_svc.select_questions_for_paper(db, cfg_paper, active_keys)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not selected_qs:
        raise HTTPException(503, "该试卷暂无可用题目,请联系管理员")

    built = attempt_service.build_attempt_content(
        db,
        paper_id=cfg_paper.id,
        questions=selected_qs,
        duration_minutes=cfg_paper.duration_minutes,
        total_score=cfg_paper.total_score,
        draw_rules=cfg_paper.draw_rules,
        section_labels=labels,
        section_order=ordered,
        anti_cheat_level=cfg_paper.anti_cheat_level or "strict",
    )

    token = token_urlsafe(32)
    attempt = ExamAttempt(
        candidate_name=name,
        candidate_phone=phone,
        token=token,
        paper_id=cfg_paper.id,
        question_order=built["question_order"],
        content_snapshot=built["content_snapshot"],
        question_scores=built["question_scores"],
        question_miss_scores=built["question_miss_scores"],
        option_orders=built["option_orders"],
        ip=request.client.host if request.client else None,
        user_agent=(request.headers.get("user-agent") or "")[:255],
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)

    deadline = attempt.started_at + timedelta(minutes=cfg_paper.duration_minutes)
    obj_total, sub_total = grading.calc_totals_by_bucket(db, attempt)

    return ExamStartResponse(
        attempt_id=attempt.id,
        token=token,
        deadline_at=deadline,
        duration_minutes=cfg_paper.duration_minutes,
        total_score=obj_total + sub_total,
        questions=_build_questions_view(attempt, db),
        section_labels=labels,
        cheating_count=0,
        is_cheating=False,
        cheating_threshold=CHEATING_THRESHOLD,
        status=attempt.status,
    )




@router.get("/{attempt_id}", response_model=ExamStartResponse)
def get_attempt(
    attempt_id: int,
    x_exam_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """断线续答:返回题目 + 已答记录 + 剩余时间。"""
    attempt = db.query(ExamAttempt).filter(ExamAttempt.id == attempt_id).first()
    if not attempt:
        raise HTTPException(404, "考试记录不存在")
    _verify_token(attempt, x_exam_token)

    
    _finalize_attempt_if_expired(attempt, db)

    cfg = grading.paper_for_attempt(db, attempt)
    deadline = attempt.started_at + timedelta(minutes=cfg.duration_minutes)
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

    return ExamStartResponse(
        attempt_id=attempt.id,
        token=attempt.token,
        deadline_at=deadline,
        duration_minutes=cfg.duration_minutes,
        total_score=obj_total + sub_total,
        questions=_build_questions_view(attempt, db),
        saved_answers=saved,
        section_labels=labels,
        cheating_count=int(attempt.cheating_count or 0),
        is_cheating=bool(attempt.is_cheating or False),
        cheating_threshold=CHEATING_THRESHOLD,
        status=attempt.status,
    )




def _cheat_event_response(attempt: ExamAttempt, threshold: int) -> CheatEventResponse:
    return CheatEventResponse(
        cheating_count=int(attempt.cheating_count or 0),
        cheating_threshold=threshold,
        is_cheating=bool(attempt.is_cheating or False),
        status=attempt.status,
    )


@router.post("/{attempt_id}/cheating-event", response_model=CheatEventResponse)
def report_cheating_event(
    attempt_id: int,
    x_exam_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """前端检测到考生离开考试页(切 tab / 失焦)时上报。
    按快照中的反作弊等级处理(设计 §6.5):`strict` 累计次数达阈值即判定作弊,自动结算并
    标记 `is_cheating`;`lenient` 只记数,不标记、不强制交卷;`off` 不计数,原样返回当前状态。
    没有该快照字段的历史 attempt 一律按 `strict` 解释(面试零回归)。"""
    attempt = db.query(ExamAttempt).filter(ExamAttempt.id == attempt_id).first()
    if not attempt:
        raise HTTPException(404, "考试记录不存在")
    _verify_token(attempt, x_exam_token)

    level, threshold = attempt_service.anti_cheat_config(attempt)

    
    if attempt.status != "in_progress":
        return _cheat_event_response(attempt, threshold)

    
    if _finalize_attempt_if_expired(attempt, db):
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




def _save_answer_core(db: Session, attempt: ExamAttempt, payload: AnswerPayload) -> None:
    """写入单题作答 —— 候选人与员工共用的规范答案落库逻辑(题目归属校验 + upsert 字段)。

    调用方需先完成:行锁定(`with_for_update`)、owner/token 校验、status==in_progress
    校验、截止时间校验(候选人与员工的截止时间算法不同,不在此函数内)。
    """
    qids = attempt.question_order or []
    if payload.question_id not in qids:
        raise HTTPException(400, "题目不在你的考卷里")

    answer = db.query(ExamAnswer).filter(
        ExamAnswer.attempt_id == attempt.id,
        ExamAnswer.question_id == payload.question_id,
    ).first()
    if not answer:
        answer = ExamAnswer(attempt_id=attempt.id, question_id=payload.question_id)
        db.add(answer)
    if payload.answer_key is not None:
        answer.answer_key = payload.answer_key.upper()[:1] if payload.answer_key else None
    if payload.answer_text is not None:
        answer.answer_text = payload.answer_text
    if payload.answer_keys is not None:
        answer.answer_keys = [str(k).upper()[:1] for k in payload.answer_keys if k]
    if payload.answer_blanks is not None:
        answer.answer_blanks = [str(b) for b in payload.answer_blanks]
    db.commit()


@router.post("/{attempt_id}/answer")
def save_answer(
    attempt_id: int,
    payload: AnswerPayload,
    x_exam_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = (
        db.query(ExamAttempt)
        .filter(ExamAttempt.id == attempt_id)
        .with_for_update()
        .first()
    )
    if not attempt:
        raise HTTPException(404, "考试记录不存在")
    _verify_token(attempt, x_exam_token)
    if attempt.status != "in_progress":
        raise HTTPException(400, "已交卷,无法修改")
    
    cfg = grading.paper_for_attempt(db, attempt)
    deadline = attempt.started_at + timedelta(minutes=cfg.duration_minutes)
    if datetime.now() > deadline + timedelta(seconds=10):
        raise HTTPException(400, "答题时间已结束")

    _save_answer_core(db, attempt, payload)
    return {"success": True}




@router.post("/{attempt_id}/submit", response_model=SubmitResponse)
def submit_exam(
    attempt_id: int,
    x_exam_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = db.query(ExamAttempt).filter(ExamAttempt.id == attempt_id).first()
    if not attempt:
        raise HTTPException(404, "考试记录不存在")
    _verify_token(attempt, x_exam_token)
    if attempt.status != "in_progress":
        obj_total, sub_total = grading.calc_totals_by_bucket(db, attempt)
        return SubmitResponse(
            score_objective=attempt.score_objective or 0,
            total_objective=obj_total,
            score_subjective=attempt.score_subjective,
            total_subjective=sub_total,
            has_subjective=sub_total > 0,
            status=attempt.status,
        )

    grading.finalize_attempt(db, attempt)
    db.commit(); db.refresh(attempt)
    obj_total, sub_total = grading.calc_totals_by_bucket(db, attempt)
    return SubmitResponse(
        score_objective=attempt.score_objective or 0,
        total_objective=obj_total,
        score_subjective=attempt.score_subjective,
        total_subjective=sub_total,
        has_subjective=sub_total > 0,
        status=attempt.status,
    )




@router.get("/{attempt_id}/result", response_model=ResultResponse)
def get_result(
    attempt_id: int,
    x_exam_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = db.query(ExamAttempt).filter(ExamAttempt.id == attempt_id).first()
    if not attempt:
        raise HTTPException(404, "考试记录不存在")
    _verify_token(attempt, x_exam_token)

    
    _finalize_attempt_if_expired(attempt, db)

    if attempt.status == "in_progress":
        raise HTTPException(400, "考试进行中,交卷后才能查看结果")

    obj_total, sub_total = grading.calc_totals_by_bucket(db, attempt)

    qmap = snapshots.question_map_for_attempt(db, attempt)
    answer_map = grading.canonical_answer_map(attempt, qmap)
    option_orders = attempt.option_orders or {}

    details = []
    for qid in attempt.question_order or []:
        q = qmap.get(qid)
        if not q:
            continue
        a = answer_map.get(qid)
        order = option_orders.get(str(qid)) or option_orders.get(qid) or []
        
        
        displayed_correct = None
        if q.correct_key and order and q.options:
            for new_idx, old_idx in enumerate(order):
                if old_idx < len(q.options) and q.options[old_idx].get("key") == q.correct_key:
                    displayed_correct = scoring.INDEX_TO_KEY.get(new_idx)
                    break
        
        correct_keys_displayed = None
        if q.type == "multi_choice" and q.correct_keys and order and q.options:
            correct_set = set(q.correct_keys)
            correct_keys_displayed = [
                scoring.INDEX_TO_KEY.get(new_idx)
                for new_idx, old_idx in enumerate(order)
                if old_idx < len(q.options) and q.options[old_idx].get("key") in correct_set
            ]
        details.append({
            "question_id": qid,
            "section": q.section,
            "section_no": q.section_no,
            "type": q.type,
            "title": q.title,
            "score": int(round(grading.question_score_for_attempt(db, attempt, q.id))),
            "your_answer_key": a.answer_key if a else None,
            "your_answer_text": a.answer_text if a else None,
            "your_answer_keys": a.answer_keys if a else None,
            "your_answer_blanks": a.answer_blanks if a else None,
            "correct_answer_key_displayed": displayed_correct,
            "correct_keys_displayed": correct_keys_displayed,
            "is_correct": a.is_correct if a else None,
            "rule_score": a.rule_score if a else None,
            "manual_score": a.manual_score if a else None,
            "ai_score": a.ai_score if a else None,
            "ai_feedback": a.ai_feedback if a else None,
            "ai_status": a.ai_status if a else None,
        })

    labels, ordered = snapshots.section_meta_for_attempt(db, attempt)

    return ResultResponse(
        attempt_id=attempt.id,
        candidate_name=attempt.candidate_name,
        submitted_at=attempt.submitted_at,
        duration_seconds=attempt.duration_seconds,
        score_objective=attempt.score_objective,
        score_subjective=attempt.score_subjective,
        score_total=attempt.score_total,
        total_objective=obj_total,
        total_subjective=sub_total,
        status=attempt.status,
        details=details,
        section_labels=labels,
        section_order=ordered,
    )
