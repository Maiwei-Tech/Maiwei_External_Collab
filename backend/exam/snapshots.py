from copy import deepcopy
from types import SimpleNamespace

from exam.models import ExamQuestion, ExamSection


def _serialize_question(question) -> dict:
    return {
        "id": question.id,
        "paper_id": question.paper_id,
        "section": question.section,
        "section_no": question.section_no,
        "type": question.type,
        "title": question.title,
        "options": deepcopy(question.options),
        "correct_key": question.correct_key,
        "correct_keys": deepcopy(question.correct_keys),
        "blanks": deepcopy(question.blanks),
        "reference_answer": question.reference_answer,
        "rubric_items": deepcopy(getattr(question, "rubric_items", None)),
        "title_image_url": question.title_image_url,
        "option_images": deepcopy(question.option_images),
        "score": question.score,
        "active": question.active,
    }


def build_attempt_snapshot(paper, questions, section_labels, section_order) -> dict:
    return {
        "version": 1,
        "paper": {
            "id": paper.id,
            "name": paper.name,
            "duration_minutes": paper.duration_minutes,
            "total_score": paper.total_score,
        },
        "section_labels": dict(section_labels),
        "section_order": list(section_order),
        "questions": {str(question.id): _serialize_question(question) for question in questions},
    }


def question_map_for_attempt(db, attempt) -> dict[int, SimpleNamespace]:
    snapshot = attempt.content_snapshot
    if snapshot is not None:
        return {
            int(question_id): SimpleNamespace(**dict(question))
            for question_id, question in (snapshot.get("questions") or {}).items()
        }

    question_ids = attempt.question_order or []
    rows = db.query(ExamQuestion).filter(ExamQuestion.id.in_(question_ids)).all()
    return {
        question.id: SimpleNamespace(**_serialize_question(question))
        for question in rows
    }


def section_meta_for_attempt(db, attempt) -> tuple[dict[str, str], list[str]]:
    snapshot = attempt.content_snapshot
    if snapshot is not None:
        return (
            dict(snapshot.get("section_labels") or {}),
            list(snapshot.get("section_order") or []),
        )

    if attempt.paper_id is None:
        return {}, []
    sections = (
        db.query(ExamSection)
        .filter(ExamSection.paper_id == attempt.paper_id)
        .order_by(ExamSection.sort_order, ExamSection.id)
        .all()
    )
    return (
        {section.key: section.label for section in sections},
        [section.key for section in sections],
    )
