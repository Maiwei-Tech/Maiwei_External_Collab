from dataclasses import dataclass
from typing import Sequence
import uuid

from sqlalchemy.orm import Session

from exam.models import ExamAssignmentBatch, ExamPaper, ExamQuestion, ExamSection
from exam import papers as papers_svc


@dataclass(frozen=True)
class SectionMergeResult:
    section: ExamSection
    moved_question_count: int
    merged_rule_count: int


def _merge_draw_rules(rules: list[dict], selected_keys: set[str], new_key: str) -> list[dict]:
    untouched = [dict(rule) for rule in rules if rule.get("section") not in selected_keys]
    merged: dict[tuple[str, int], dict] = {}
    order: list[tuple[str, int]] = []
    for raw in rules:
        if raw.get("section") not in selected_keys:
            continue
        rule = dict(raw)
        key = (str(rule.get("type") or ""), int(rule.get("score") or 0))
        miss_score = rule.get("miss_score")
        if key not in merged:
            merged[key] = {
                "section": new_key,
                "type": key[0],
                "score": key[1],
                "count": int(rule.get("count") or 0),
            }
            if miss_score is not None:
                merged[key]["miss_score"] = int(miss_score)
            order.append(key)
            continue
        existing_miss = merged[key].get("miss_score")
        normalized_miss = int(miss_score) if miss_score is not None else None
        if existing_miss != normalized_miss:
            raise ValueError("相同题型和分值的多选规则存在不同漏选得分，请先统一后再合并")
        merged[key]["count"] += int(rule.get("count") or 0)
    return [merged[key] for key in order] + untouched


def _ensure_no_frozen_batch_reference(db: Session, paper_id: int, selected_keys: set[str]) -> None:
    rows = db.query(
        ExamAssignmentBatch.id,
        ExamAssignmentBatch.policy_snapshot,
    ).filter(
        ExamAssignmentBatch.paper_id == paper_id,
        ExamAssignmentBatch.status != "canceled",
    ).all()
    for batch_id, snapshot in rows:
        policy = dict(snapshot or {})
        draw_rules = list(policy.get("draw_rules") or [])
        per_section_count = dict(policy.get("per_section_count") or {})
        if any(rule.get("section") in selected_keys for rule in draw_rules) or selected_keys.intersection(per_section_count):
            raise ValueError(f"题组仍被未取消的员工考试指派批次 #{batch_id} 引用，请先处理该批次")


def merge_sections(
    db: Session,
    *,
    paper: ExamPaper,
    sections: Sequence[ExamSection],
    label: str,
) -> SectionMergeResult:
    ordered = sorted(sections, key=lambda section: (section.sort_order, section.id))
    selected_keys = {section.key for section in ordered}
    if len(selected_keys) < 2:
        raise ValueError("请至少选择两个不同题组")
    clean_label = label.strip()
    if not clean_label:
        raise ValueError("合并后的题组名称不能为空")
    _ensure_no_frozen_batch_reference(db, paper.id, selected_keys)

    new_key = f"s_{uuid.uuid4().hex[:8]}"
    while db.query(ExamSection.id).filter(ExamSection.key == new_key).first():
        new_key = f"s_{uuid.uuid4().hex[:8]}"
    new_section = ExamSection(
        paper_id=paper.id,
        key=new_key,
        label=clean_label,
        sort_order=ordered[0].sort_order,
        active=True,
    )
    db.add(new_section)
    db.flush()

    questions = db.query(ExamQuestion).filter(
        ExamQuestion.paper_id == paper.id,
        ExamQuestion.section.in_(selected_keys),
    ).all()
    section_rank = {section.key: index for index, section in enumerate(ordered)}
    questions.sort(key=lambda question: (section_rank[question.section], question.section_no, question.id))
    for number, question in enumerate(questions, start=1):
        question.section = new_key
        question.section_no = len(questions) + number
    db.flush()
    for number, question in enumerate(questions, start=1):
        question.section_no = number

    per_section_count = dict(paper.per_section_count or {})
    merged_count = sum(int(per_section_count.pop(key, 0) or 0) for key in selected_keys)
    if merged_count:
        per_section_count[new_key] = merged_count
    paper.per_section_count = per_section_count
    paper.draw_rules = _merge_draw_rules(list(paper.draw_rules or []), selected_keys, new_key)
    for section in ordered:
        db.delete(section)

    db.flush()
    papers_svc.validate_paper_draw_rule_capacity(db, paper.id)
    merged_rule_count = sum(1 for rule in paper.draw_rules if rule.get("section") == new_key)
    return SectionMergeResult(
        section=new_section,
        moved_question_count=len(questions),
        merged_rule_count=merged_rule_count,
    )
