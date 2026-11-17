"""答卷复盘视图组装 —— 员工本人复盘与组长/管理员团队复盘的**唯一**实现(设计 §9)。

从 `employee_router.review_my_attempt` 抽出。两个入口的鉴权口径不同(本人 owner-scoped
vs 团队 scope),但「一份答卷长什么样」必须只有一份代码:乱序选项的显示键换算、多选
`miss_score` 快照、AI/人工评分字段等只要复制一份就会漂移。

本模块只读,不写任何行。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from exam import grading, scoring, snapshots
from exam.models import ExamAttempt


def build_attempt_review(db: Session, attempt: ExamAttempt) -> dict:
    """组装一份已交卷答卷的完整复盘(含正确答案 / 评分标准 / AI 评语)。

    调用方负责鉴权与「是否还在作答中」的判断 —— 这里只管拼数据。
    """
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

        
        
        
        
        options_displayed = None
        if q.type in ("single_choice", "multi_choice") and q.options:
            opts_view = scoring.shuffle_options_for_render(q.options, order)
            
            options_displayed = [{k: v for k, v in o.items() if not k.startswith("_")} for o in opts_view]

        detail = {
            "question_id": qid,
            "section": q.section,
            "section_no": q.section_no,
            "type": q.type,
            "title": q.title,
            "title_image_url": q.title_image_url,
            "options": options_displayed,
            "score": int(round(grading.question_score_for_attempt(db, attempt, qid))),
            "your_answer_key": a.answer_key if a else None,
            "your_answer_text": a.answer_text if a else None,
            "your_answer_keys": a.answer_keys if a else None,
            "your_answer_blanks": a.answer_blanks if a else None,
            "correct_answer_key_displayed": displayed_correct,
            "correct_keys_displayed": correct_keys_displayed,
            "blanks": list(q.blanks) if q.blanks else None,
            "reference_answer": q.reference_answer,
            "rubric_items": q.rubric_items,
            "is_correct": a.is_correct if a else None,
            "rule_score": a.rule_score if a else None,
            "manual_score": a.manual_score if a else None,
            "reviewer_comment": a.reviewer_comment if a else None,
            "ai_score": a.ai_score if a else None,
            "ai_feedback": a.ai_feedback if a else None,
            "ai_status": a.ai_status if a else None,
        }
        
        
        if q.type == "multi_choice":
            miss = grading.question_miss_score_for_attempt(db, attempt, qid)
            detail["miss_score"] = int(round(miss)) if miss is not None else None
        details.append(detail)

    labels, ordered = snapshots.section_meta_for_attempt(db, attempt)
    paper_name = ((attempt.content_snapshot or {}).get("paper") or {}).get("name", "")

    return {
        "attempt_id": attempt.id,
        "assignment_id": attempt.assignment_id,
        "attempt_no": attempt.attempt_no,
        "paper_name": paper_name,
        "submitted_at": attempt.submitted_at,
        "duration_seconds": attempt.duration_seconds,
        "score_objective": attempt.score_objective,
        "score_subjective": attempt.score_subjective,
        "score_total": attempt.score_total,
        "total_objective": obj_total,
        "total_subjective": sub_total,
        "status": attempt.status,
        "details": details,
        "section_labels": labels,
        "section_order": ordered,
    }
