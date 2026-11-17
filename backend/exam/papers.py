"""试卷(Paper)纯业务逻辑 — code 生成 / 解析 / 抽题 scope / 复制卷 / 默认卷。

router / admin_router 只做薄封装,业务在这里,便于单测(sqlite 内存库)。
"""
from __future__ import annotations

from copy import deepcopy
import random
import secrets
from typing import List, Optional

from sqlalchemy.orm import Session

from exam.models import ExamPaper, ExamQuestion, ExamAttempt, ExamSection


def gen_paper_code() -> str:
    """候选人入口口令 — 随机 urlsafe,约 11 字符,不可猜。"""
    return secrets.token_urlsafe(8)


def get_paper_by_code(db: Session, code: str) -> Optional[ExamPaper]:
    if not code:
        return None
    return db.query(ExamPaper).filter(ExamPaper.code == code).first()


def get_default_paper(db: Session) -> Optional[ExamPaper]:
    p = db.query(ExamPaper).filter(ExamPaper.is_default == True).first()  # noqa: E712
    if p is not None:
        return p
    return (
        db.query(ExamPaper)
        .filter(ExamPaper.active == True)  # noqa: E712
        .order_by(ExamPaper.sort_order, ExamPaper.id)
        .first()
    )


def resolve_paper(db: Session, code: Optional[str]) -> Optional[ExamPaper]:
    if code:
        return get_paper_by_code(db, code)
    return get_default_paper(db)


def set_default_paper(db: Session, paper_id: int) -> None:
    db.query(ExamPaper).filter(
        ExamPaper.is_default == True, ExamPaper.id != paper_id  # noqa: E712
    ).update({"is_default": False})
    p = db.query(ExamPaper).filter(ExamPaper.id == paper_id).first()
    if p is not None:
        p.is_default = True
    db.commit()


def paper_question_count(db: Session, paper_id: int, *, active_only: bool = True) -> int:
    q = db.query(ExamQuestion).filter(ExamQuestion.paper_id == paper_id)
    if active_only:
        q = q.filter(ExamQuestion.active == True)  # noqa: E712
    return q.count()


def paper_attempt_count(db: Session, paper_id: int) -> int:
    return db.query(ExamAttempt).filter(ExamAttempt.paper_id == paper_id).count()


def draw_rule_totals(rules: list[dict]) -> tuple[int, int]:
    """返回规则合计的(题数, 满分)。"""
    total_questions = sum(max(0, int(rule.get("count") or 0)) for rule in rules)
    total_score = sum(
        max(0, int(rule.get("count") or 0)) * max(0, int(rule.get("score") or 0))
        for rule in rules
    )
    return total_questions, total_score


def draw_rules_capacity_ok(db: Session, paper_id: int, rules: list) -> bool:
    """按抽题规则校验当前有效题池是否仍满足每条规则的 count(§9 共享核心)。

    调用方决定传入哪份 rules:面试传试卷当前 `draw_rules`;员工侧传批次冻结的
    `policy_snapshot["draw_rules"]`(设计 §6.2 步骤 8)。
    """
    for rule in (rules or []):
        section = str(rule.get("section") or "")
        qtype = str(rule.get("type") or "")
        score = int(rule.get("score") or 0)
        count = int(rule.get("count") or 0)
        if count <= 0:
            continue
        pool_count = db.query(ExamQuestion).filter(
            ExamQuestion.paper_id == paper_id,
            ExamQuestion.section == section,
            ExamQuestion.type == qtype,
            ExamQuestion.score == score,
            ExamQuestion.active == True,  # noqa: E712
        ).count()
        if pool_count < count:
            return False
    return True


def validate_paper_draw_rule_capacity(db: Session, paper_id: int) -> None:
    """Ensure every configured exact draw rule still has enough active questions."""
    paper = db.query(ExamPaper).filter(ExamPaper.id == paper_id).first()
    if paper is None:
        return
    if not draw_rules_capacity_ok(db, paper_id, paper.draw_rules):
        raise ValueError("抽题规则的题库数量不足")


def select_questions_by_rules(
    db: Session,
    paper_id: int,
    rules: list,
    active_section_keys: set,
    per_section_count: Optional[dict] = None,
) -> List[ExamQuestion]:
    """按抽题规则抽题(§9 共享核心)；rules 为空回退 per_section_count。

    调用方决定传入哪份 rules/per_section_count:面试传试卷当前配置;员工侧传批次
    冻结的 `policy_snapshot`(设计 §6.2 步骤 8「抽题规则随批次创建时刻冻结」)。
    """
    rules = list(rules or [])
    if rules:
        selected: List[ExamQuestion] = []
        for rule in rules:
            section = str(rule.get("section") or "")
            if section not in active_section_keys:
                raise ValueError("抽题规则引用的分组已停用或不存在")
            qtype = str(rule.get("type") or "")
            score = int(rule.get("score") or 0)
            count = int(rule.get("count") or 0)
            if score <= 0 or count <= 0:
                continue
            pool = (
                db.query(ExamQuestion)
                .filter(
                    ExamQuestion.active == True,  # noqa: E712
                    ExamQuestion.paper_id == paper_id,
                    ExamQuestion.section == section,
                    ExamQuestion.type == qtype,
                    ExamQuestion.score == score,
                )
                .all()
            )
            if len(pool) < count:
                raise ValueError("抽题规则的题库数量不足")
            selected.extend(random.sample(pool, count))
        return selected

    psc = dict(per_section_count or {})
    selected: List[ExamQuestion] = []
    for sec, want in psc.items():
        want = int(want or 0)
        if want <= 0 or sec not in active_section_keys:
            continue
        pool = (
            db.query(ExamQuestion)
            .filter(
                ExamQuestion.active == True,  # noqa: E712
                ExamQuestion.section == sec,
                ExamQuestion.paper_id == paper_id,
            )
            .all()
        )
        if not pool:
            continue
        random.shuffle(pool)
        selected.extend(pool[:want])
    return selected


def select_questions_for_paper(
    db: Session, paper: ExamPaper, active_section_keys: set
) -> List[ExamQuestion]:
    """新规则按分组/题型/分值抽题；旧卷回退 per_section_count。"""
    return select_questions_by_rules(
        db, paper.id, paper.draw_rules, active_section_keys, paper.per_section_count
    )


def freeze_miss_scores(draw_rules: list, selected_qs: List[ExamQuestion]) -> Optional[dict]:
    """按 (section,type,score) 唯一键,把每条多选规则的 miss_score 冻结到每题 {qid: miss_score}。

    draw_rules 的 (section,type,score) 三元组去重(见 admin_router._normalize_draw_rules),
    且抽到的题 section/type/score 恒等于所属规则,故可由题反查其 miss_score。无配置返回 None。
    """
    miss_by_key = {
        (r.get("section"), r.get("type"), int(r.get("score") or 0)): int(r["miss_score"])
        for r in (draw_rules or [])
        if r.get("type") == "multi_choice" and r.get("miss_score") is not None
    }
    if not miss_by_key:
        return None
    frozen = {
        str(q.id): miss_by_key[(q.section, q.type, q.score)]
        for q in selected_qs
        if (q.section, q.type, q.score) in miss_by_key
    }
    return frozen or None


def duplicate_paper(db: Session, paper_id: int) -> ExamPaper:
    """克隆整卷 + 全部题目为新卷。新 code、is_default=False、名后缀「(副本)」。

    题图 URL 直接复用(共享同一 /static 文件,只读安全)。
    """
    src = db.query(ExamPaper).filter(ExamPaper.id == paper_id).first()
    if src is None:
        raise LookupError("试卷不存在")
    source_sections = (
        db.query(ExamSection)
        .filter(ExamSection.paper_id == src.id)
        .order_by(ExamSection.sort_order.asc(), ExamSection.id.asc())
        .all()
    )
    source_questions = (
        db.query(ExamQuestion)
        .filter(ExamQuestion.paper_id == src.id)
        .order_by(ExamQuestion.id.asc())
        .all()
    )
    section_keys = {section.key for section in source_sections}
    used_section_keys = {question.section for question in source_questions}
    used_section_keys.update((src.per_section_count or {}).keys())
    used_section_keys.update(str(rule.get("section") or "") for rule in (src.draw_rules or []))
    if used_section_keys - section_keys:
        raise ValueError("源试卷存在未归属分组的题目或抽题配置")

    max_row = db.query(ExamPaper).order_by(ExamPaper.sort_order.desc()).first()
    next_order = (max_row.sort_order + 10) if max_row else 10
    new = ExamPaper(
        name=f"{src.name}(副本)",
        code=gen_paper_code(),
        duration_minutes=src.duration_minutes,
        total_score=src.total_score,
        per_section_count={},
        draw_rules=[],
        active=True,
        is_default=False,
        sort_order=next_order,
        audience=src.audience,
        pass_score=src.pass_score,
        max_attempts=src.max_attempts,
        retake_interval_days=src.retake_interval_days,
        score_rule=src.score_rule,
        anti_cheat_level=src.anti_cheat_level,
    )
    db.add(new)
    db.flush()  
    section_key_map: dict[str, str] = {}
    new_section_keys: set[str] = set()
    for section in source_sections:
        new_key = f"s_{secrets.token_hex(4)}"
        while new_key in new_section_keys or db.query(ExamSection).filter(
            ExamSection.key == new_key
        ).first():
            new_key = f"s_{secrets.token_hex(4)}"
        new_section_keys.add(new_key)
        section_key_map[section.key] = new_key
        db.add(ExamSection(
            paper_id=new.id,
            key=new_key,
            label=section.label,
            sort_order=section.sort_order,
            active=section.active,
        ))
    new.per_section_count = {
        section_key_map[key]: max(0, int(value or 0))
        for key, value in (src.per_section_count or {}).items()
    }
    new.draw_rules = [
        {
            "section": section_key_map[str(rule.get("section") or "")],
            "type": str(rule.get("type") or ""),
            "score": int(rule.get("score") or 0),
            "count": int(rule.get("count") or 0),
            **({"miss_score": int(rule["miss_score"])} if rule.get("miss_score") is not None else {}),
        }
        for rule in (src.draw_rules or [])
    ]

    for q in source_questions:
        db.add(ExamQuestion(
            paper_id=new.id, section=section_key_map[q.section], section_no=q.section_no,
            type=q.type, title=q.title, options=deepcopy(q.options), correct_key=q.correct_key,
            correct_keys=deepcopy(q.correct_keys), blanks=deepcopy(q.blanks),
            reference_answer=q.reference_answer, rubric_items=deepcopy(q.rubric_items),
            title_image_url=q.title_image_url,
            option_images=deepcopy(q.option_images), score=q.score, active=q.active,
        ))
    db.commit()
    db.refresh(new)
    return new
