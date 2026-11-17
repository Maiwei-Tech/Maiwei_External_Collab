"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import logging
import math
import re
import time
from typing import Callable, Optional

from sqlalchemy.orm import Session

import database as _db
from exam.models import ExamQuestion, ExamAnswer, ExamAttempt
from exam import scoring, grading
from listing.services.ai_minimax import call_minimax  

logger = logging.getLogger("exam.ai_grading")
MAX_AI_ATTEMPTS = 3
EXAM_AI_PROMPT_VERSION = "exam-ai-grading-v1"


def _audit_metadata(model: object = None) -> dict:
    metadata = {"prompt_version": EXAM_AI_PROMPT_VERSION}
    if isinstance(model, str) and model.strip():
        metadata["model"] = model.strip()[:120]
    return metadata


def _weighted_rubric_items(question: ExamQuestion) -> list[dict]:
    items = list(getattr(question, "rubric_items", None) or [])
    if question.type != "subjective" or not items:
        return []
    try:
        if any(not isinstance(item, dict) or int(item.get("points") or 0) <= 0 for item in items):
            return []
    except (AttributeError, TypeError, ValueError):
        return []
    return items


def build_prompt(question: ExamQuestion, answer: ExamAnswer) -> str:
    rubric = (question.reference_answer or "").strip()
    if question.type == "fill_blank":
        blanks = question.blanks or []
        required_indexes = ", ".join(str(i) for i in range(len(blanks)))
        filled = answer.answer_blanks or []
        lines = []
        for i, ref in enumerate(blanks):
            got = filled[i] if i < len(filled) else ""
            lines.append(f"空{i+1}: 参考答案「{ref}」,考生填「{got}」")
        body = "\n".join(lines)
        return (
            "你是阅卷老师。下面是一道填空题,请逐空判分:每空按语义是否与参考答案一致给 0~1 分"
            "(完全正确=1,部分/近义酌情,错误=0)。同义、大小写、简繁、标点差异视为正确。\n"
            f"题干:{question.title}\n{body}\n"
            f"{('评分要点:' + rubric) if rubric else ''}\n"
            "Return every blank index exactly once, with i values "
            f"{required_indexes or '(none)'}.\n"
            '只返回严格 JSON,形如 {"blanks":[{"i":0,"score":1,"reason":"..."}],"overall":"..."}。'
        )
    rubric_items = _weighted_rubric_items(question)
    if len(rubric_items) == 1:
        item = rubric_items[0]
        return (
            "You are grading a subjective response against one rubric criterion. "
            "Return one overall score from 0 to 1.\n"
            f"Question: {question.title}\n"
            f"Criterion ({item.get('points')} points): {item.get('criterion')}\n"
            f"Candidate response: {answer.answer_text or '(empty)'}\n"
            'Return strict JSON: {"score":0.8,"reason":"..."}.'
        )
    if rubric_items:
        rubric_lines = "\n".join(
            f"{i}. ({item.get('points')} points) {item.get('criterion')}"
            for i, item in enumerate(rubric_items)
        )
        return (
            "You are grading a subjective response. Score every rubric item from 0 to 1. "
            "Return each item index exactly once.\n"
            f"Question: {question.title}\nRubric:\n{rubric_lines}\n"
            f"Candidate response: {answer.answer_text or '(empty)'}\n"
            'Return strict JSON: {"items":[{"i":0,"score":0.8,"reason":"..."}],"overall":"..."}.'
        )
    
    return (
        "你是阅卷老师。请给下面主观题作答按与「评分要点」的契合度打 0~1 分(0=完全不相关,1=充分覆盖要点),并给一句简短评语。\n"
        f"题干:{question.title}\n评分要点:{rubric or '(未提供,按合理性酌情)'}\n"
        f"考生作答:{answer.answer_text or '(空)'}\n"
        '只返回严格 JSON,形如 {"score":0.8,"reason":"..."}。'
    )


def parse_ai_result(text: str) -> float:
    """从 MiniMax 文本解析出 0~1 的 fraction。填空取各空均值。解析失败 raise。"""
    t = (text or "").strip()
    t = re.sub(r"^```(json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t).strip()
    m = re.search(r"\{[\s\S]*\}", t)
    if not m:
        raise ValueError("no json in AI output")
    data = json.loads(m.group(0))
    if isinstance(data.get("blanks"), list) and data["blanks"]:
        scores = [float(b.get("score", 0)) for b in data["blanks"] if isinstance(b, dict)]
        if not scores:
            raise ValueError("empty blanks scores")
        frac = sum(scores) / len(scores)
    else:
        frac = float(data.get("score"))
    if not math.isfinite(frac):
        raise ValueError("non-finite AI score")
    return max(0.0, min(1.0, frac))


def _parse_ai_json(text: str) -> dict:
    t = (text or "").strip()
    t = re.sub(r"^```(json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t).strip()
    match = re.search(r"\{[\s\S]*\}", t)
    if not match:
        raise ValueError("no json in AI output")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("AI output must be an object")
    return data


def _normalized_ai_score(value) -> float:
    if isinstance(value, bool):
        raise ValueError("AI score must be numeric")
    score = float(value)
    if not math.isfinite(score):
        raise ValueError("non-finite AI score")
    if not 0 <= score <= 1:
        raise ValueError("AI score must be between 0 and 1")
    return score


def _normalize_complete_indexes(raw_items: list, expected_count: int, item_label: str) -> list[dict]:
    if not isinstance(raw_items, list):
        raise ValueError(f"missing {item_label} scores")
    indexes = [item.get("i") for item in raw_items if isinstance(item, dict)]
    if len(indexes) != len(raw_items) or any(isinstance(i, bool) or not isinstance(i, int) for i in indexes):
        raise ValueError(f"invalid {item_label} index")
    zero_based = set(range(expected_count))
    one_based = set(range(1, expected_count + 1))
    actual = set(indexes)
    if len(actual) != len(indexes):
        raise ValueError(f"duplicate {item_label} index")
    if actual == zero_based:
        offset = 0
    elif actual == one_based:
        offset = 1
    else:
        raise ValueError(
            f"expected indexes {sorted(zero_based)} or {sorted(one_based)}, got {sorted(actual)}"
        )
    return [{**item, "i": item["i"] - offset} for item in raw_items]


def parse_ai_result_detail(question: ExamQuestion, text: str) -> tuple[float, dict]:
    data = _parse_ai_json(text)
    rubric_items = _weighted_rubric_items(question)
    if len(rubric_items) == 1:
        if "score" not in data:
            raise ValueError("missing rubric score")
        fraction = _normalized_ai_score(data.get("score"))
        reason = str(data.get("reason") or data.get("overall") or "")[:500]
        return fraction, {
            "items": [{"i": 0, "score": fraction, "reason": reason}],
            "overall": reason,
        }
    if rubric_items:
        raw_items = _normalize_complete_indexes(data.get("items"), len(rubric_items), "rubric item")
        scores: dict[int, float] = {}
        details: dict[int, dict] = {}
        for item in raw_items:
            index = item.get("i")
            scores[index] = _normalized_ai_score(item.get("score"))
            details[index] = {
                "i": index,
                "score": scores[index],
                "reason": str(item.get("reason") or "")[:500],
            }
        expected = set(range(len(rubric_items)))
        weights = [int(item.get("points") or 0) for item in rubric_items]
        if any(weight <= 0 for weight in weights):
            raise ValueError("invalid rubric weights")
        fraction = sum(weights[index] * scores[index] for index in expected) / sum(weights)
        return fraction, {
            "items": [details[index] for index in range(len(rubric_items))],
            "overall": str(data.get("overall") or "")[:500],
        }

    if question.type == "fill_blank":
        raw_blanks = _normalize_complete_indexes(data.get("blanks"), len(question.blanks or []), "blank")
        expected = set(range(len(question.blanks or [])))
        scores: dict[int, float] = {}
        details: dict[int, dict] = {}
        for item in raw_blanks:
            index = item.get("i")
            scores[index] = _normalized_ai_score(item.get("score"))
            details[index] = {
                "i": index,
                "score": scores[index],
                "reason": str(item.get("reason") or "")[:500],
            }
        if not expected:
            raise ValueError("fill-blank question has no blanks")
        return (
            sum(scores[index] for index in expected) / len(expected),
            {
                "blanks": [details[index] for index in range(len(expected))],
                "overall": str(data.get("overall") or "")[:500],
            },
        )

    fraction = _normalized_ai_score(data.get("score"))
    return fraction, {
        "score": fraction,
        "reason": str(data.get("reason") or data.get("overall") or "")[:500],
    }


def grade_one_answer(db: Session, answer: ExamAnswer, question: ExamQuestion, pq: float) -> None:
    """判一条 AI 答案;成功写 graded,失败 ai_attempts+1(达上限→failed,否则留 pending 待重试)。"""
    model = None
    try:
        prompt = build_prompt(question, answer)
        result = call_minimax(prompt, max_tokens=4096, timeout=120)
        model = result.get("model")
        text = result.get("text") or ""
        frac, detail = parse_ai_result_detail(question, text)
        answer.ai_score = int(round(pq * frac))
        answer.ai_feedback = extract_feedback(text)[:2000]
        metadata = _audit_metadata(model)
        answer.ai_detail = {**detail, **metadata}
        answer.ai_status = "graded"
        grading.record_grade_event(
            db,
            answer,
            source="ai",
            score=answer.ai_score,
            comment=answer.ai_feedback,
            detail={"outcome": "graded", "fraction": frac, "ai": answer.ai_detail, **metadata},
        )
    except Exception as e:  # noqa: BLE001
        answer.ai_attempts = int(answer.ai_attempts or 0) + 1
        answer.ai_feedback = str(e)[:500]
        answer.ai_status = "failed" if answer.ai_attempts >= MAX_AI_ATTEMPTS else "pending"
        answer.ai_detail = {
            "outcome": answer.ai_status,
            "error": answer.ai_feedback,
            "attempts": answer.ai_attempts,
            **_audit_metadata(model),
        }
        grading.record_grade_event(
            db,
            answer,
            source="ai",
            score=None,
            comment=answer.ai_feedback,
            detail=dict(answer.ai_detail),
        )
        logger.warning("event=exam.ai_grade.fail answer_id=%s attempts=%s err=%s",
                       answer.id, answer.ai_attempts, str(e)[:200])


def extract_feedback(text: str) -> str:
    try:
        t = re.sub(r"^```(json)?\s*", "", (text or "").strip())
        t = re.sub(r"\s*```$", "", t).strip()
        m = re.search(r"\{[\s\S]*\}", t)
        data = json.loads(m.group(0)) if m else {}
        return str(data.get("reason") or data.get("overall") or "")
    except Exception:
        return ""


def run_exam_ai_grading_job(db_factory: Optional[Callable[[], Session]] = None, *, limit: int = 20) -> dict:
    """判规范 pending 答案:每判完一道即结算所属答卷,并有界兜底复核 submitted 答卷。

    - pending 按 (attempt_id, id) 领取,使同一答卷的题目连续处理,先开始的先判完。
    - 逐题即时汇总:该题所属答卷若已无 pending/failed AI 题,立即转 graded,不等整批结束
      (此前要等本批最多 limit 题全部判完才统一汇总,单轮可长达数分钟,造成"题判完但答卷仍判分中")。
    """
    factory = db_factory or _db.SessionLocal
    db = factory()
    started = time.monotonic()
    graded = 0
    failed = 0
    finalized = 0
    affected: set = set()
    finalized_ids: set = set()
    try:
        pend = (
            db.query(ExamAnswer)
            .filter(ExamAnswer.ai_status == "pending")
            .order_by(ExamAnswer.attempt_id.asc(), ExamAnswer.id.asc())
            .limit(limit)
            .all()
        )
        for a in pend:
            at = db.query(ExamAttempt).filter(ExamAttempt.id == a.attempt_id).first()
            if at is None:
                continue
            qmap = grading._qmap(db, at)
            q = qmap.get(a.question_id)
            if q is None or q.type not in scoring.AI_TYPES:
                continue
            canonical = grading.canonical_answer_map(at, qmap).get(a.question_id)
            if canonical is None or canonical.id != a.id:
                continue
            grade_one_answer(db, a, q, grading.question_score_for_attempt(db, at, q.id))
            if a.ai_status == "graded":
                graded += 1
            else:
                failed += 1
            
            was_submitted = at.status == "submitted"
            grading.recompute_grading_state(db, at)
            db.commit()
            affected.add(at.id)
            if was_submitted and at.status == "graded" and at.id not in finalized_ids:
                finalized += 1
                finalized_ids.add(at.id)

        
        
        submitted = (
            db.query(ExamAttempt)
            .filter(ExamAttempt.status == "submitted")
            .order_by(ExamAttempt.id.desc())
            .limit(limit)
            .all()
        )
        reconciled = len(submitted)
        for attempt in submitted:
            if attempt.id in affected:
                continue
            was_submitted = attempt.status == "submitted"
            grading.recompute_grading_state(db, attempt)
            if was_submitted and attempt.status == "graded" and attempt.id not in finalized_ids:
                finalized += 1
                finalized_ids.add(attempt.id)
        db.commit()

        if pend or reconciled:
            pending_remaining = (
                db.query(ExamAnswer).filter(ExamAnswer.ai_status == "pending").count()
            )
            logger.info(
                "event=exam.ai_grade.round picked=%s graded=%s failed=%s finalized=%s "
                "reconciled=%s pending_remaining=%s elapsed=%.1fs",
                len(pend), graded, failed, finalized, reconciled, pending_remaining,
                time.monotonic() - started,
            )
        return {
            "graded": graded,
            "attempts_finalized": finalized,
            "attempts_reconciled": reconciled,
        }
    finally:
        db.close()


def register_scheduled_job(startup: bool = True, quiet: bool = False) -> None:
    """把周期判分任务挂到共享 scheduler(仅 scheduler 进程会调 register_application_jobs)。"""
    from scheduler import get_scheduler, CN_TZ
    from apscheduler.triggers.interval import IntervalTrigger
    sched = get_scheduler()
    if sched is None:
        return
    sched.add_job(
        run_exam_ai_grading_job,
        trigger=IntervalTrigger(seconds=45, timezone=CN_TZ),
        id="exam_ai_grading", name="Exam AI grading (45s)",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    if not quiet:
        print("[exam] AI grading job registered (45s)")
