"""员工侧开考/续答/交卷编排(设计 §5.1/§6.2/§6.3)。

「建 attempt」的乱序/快照/分值配方是 `build_attempt_content()`(设计 §9「必须共享」),
候选人侧 `router.py::start_exam` 也调它;抽题核心改用 `papers.select_questions_by_rules`,
并且传入的是批次冻结的 `policy_snapshot["draw_rules"]`(而不是试卷当前的
`draw_rules`)——这是「抽题规则随批次创建时刻冻结」的关键保证(设计 §6.2 步骤 8),
冻结-vs-活的这份差异留在各自调用方解析输入的那一段,不进 `build_attempt_content()`。

本模块不 import `router`(候选人 handler),避免服务层反向依赖 FastAPI 路由模块;
反过来 `router.py` 可以 import 本模块。
"""
from __future__ import annotations

from datetime import datetime
from secrets import token_urlsafe
from types import SimpleNamespace
from typing import Optional

from sqlalchemy.orm import Session

from auth.models import User
from exam import assignments as assignments_svc
from exam import grading
from exam import papers as papers_svc
from exam import scoring
from exam import snapshots
from exam.models import ExamAssignment, ExamAttempt, ExamPaper, ExamSection



CHEATING_THRESHOLD = 3


class EligibilityError(Exception):
    """开考资格校验未通过。`code` 对应设计 §7.3 的稳定错误码,供路由层映射 HTTP 409/404。"""

    def __init__(self, code: str, next_attempt_at: Optional[datetime] = None):
        super().__init__(code)
        self.code = code
        self.next_attempt_at = next_attempt_at


def _load_section_meta(db: Session, paper_id: Optional[int]) -> tuple[dict[str, str], list[str], set[str]]:
    """读取题库分组元数据(设计 §9「必须共享」——候选人侧 `router.py` 从这里 import,
    不再各自维护一份)。

    返回 (labels, ordered_keys, active_keys):
      - labels:    { key: label }  — 全量(含 inactive,前端展示历史 attempt 还能看到中文名)
      - ordered_keys: [key] 按 sort_order 升序(用于结果页分组排序)
      - active_keys:  active=True 的 key 集合(用于 /start 抽题时过滤)
    """
    if paper_id is None:
        return {}, [], set()
    rows = (
        db.query(ExamSection)
        .filter(ExamSection.paper_id == paper_id)
        .order_by(ExamSection.sort_order, ExamSection.id)
        .all()
    )
    labels = {r.key: r.label for r in rows}
    ordered = [r.key for r in rows]
    active = {r.key for r in rows if r.active}
    return labels, ordered, active


def anti_cheat_config(attempt: ExamAttempt) -> tuple[str, int]:
    """从 attempt 的 `content_snapshot["anti_cheat"]` 读等级 + 阈值(设计 §6.5)。

    候选人侧 `router.py` 和员工侧 `employee_router.py` 共用这一读法:没有该快照字段的
    历史 attempt 一律按 `strict` 解释,保持面试行为不变。
    """
    anti_cheat = (attempt.content_snapshot or {}).get("anti_cheat") or {}
    level = anti_cheat.get("level") or "strict"
    threshold = int(anti_cheat.get("threshold") or CHEATING_THRESHOLD)
    return level, threshold


def build_attempt_content(
    db: Session,
    *,
    paper_id: int,
    questions: list,
    duration_minutes: int,
    total_score: int,
    draw_rules: list,
    section_labels: dict[str, str],
    section_order: list[str],
    anti_cheat_level: str,
) -> dict:
    """建 attempt 的题序乱序 / 选项乱序 / 快照 / 分值快照(设计 §9「必须共享」)。

    候选人侧(`router.py::start_exam`,传试卷当前值)和员工侧(本模块 `start_or_resume`,
    传批次冻结的 `policy_snapshot` 值)公用同一份配方——各自先解析出自己那份「活的」还是
    「冻结的」输入,再统一调这里,构建逻辑只有一处。
    """
    qids = [q.id for q in questions]
    question_order = scoring.shuffle_questions(qids)
    qmap_opts = {q.id: q.options for q in questions}
    option_orders_str = {str(k): v for k, v in scoring.gen_option_orders(qmap_opts).items()}

    paper = db.query(ExamPaper).filter(ExamPaper.id == paper_id).first()
    paper_meta = SimpleNamespace(
        id=paper_id,
        name=paper.name if paper else "",
        duration_minutes=duration_minutes,
        total_score=total_score,
    )
    content_snapshot = snapshots.build_attempt_snapshot(paper_meta, questions, section_labels, section_order)
    content_snapshot["anti_cheat"] = {
        "level": anti_cheat_level or "strict",
        "threshold": CHEATING_THRESHOLD,
    }

    return {
        "question_order": question_order,
        "option_orders": option_orders_str,
        "content_snapshot": content_snapshot,
        "question_scores": {str(q.id): q.score for q in questions} if draw_rules else None,
        "question_miss_scores": papers_svc.freeze_miss_scores(draw_rules, questions),
    }


def _next_attempt_no(db: Session, assignment_id: int) -> int:
    nums = [
        n for (n,) in db.query(ExamAttempt.attempt_no)
        .filter(ExamAttempt.assignment_id == assignment_id)
        .all()
        if n is not None
    ]
    return (max(nums) + 1) if nums else 1


def start_or_resume(db: Session, assignment: ExamAssignment, user: User) -> ExamAttempt:
    """幂等开始/续答(设计 §6.2)。

    先锁定个人指派行(防双击并发创建两份进行中答卷);有 in_progress attempt 直接续答返回,
    不占次数;否则跑资格校验,通过后按批次冻结的 policy_snapshot 抽题、建 attempt。
    """
    query = db.query(ExamAssignment).filter(ExamAssignment.id == assignment.id)
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        query = query.with_for_update()
    locked = query.first()
    if locked is None:
        raise EligibilityError("not_found")

    elig = assignments_svc.eligibility(db, locked, user)
    if elig["existing_attempt_id"] is not None:
        existing = db.get(ExamAttempt, elig["existing_attempt_id"])
        if existing is not None:
            return existing
    if not elig["can_start"]:
        raise EligibilityError(elig["code"], elig.get("next_attempt_at"))

    batch = locked.batch
    policy = batch.policy_snapshot or {}
    rules = policy.get("draw_rules") or []
    per_section_count = policy.get("per_section_count") or {}
    labels, ordered, active_keys = _load_section_meta(db, batch.paper_id)

    try:
        selected_qs = papers_svc.select_questions_by_rules(
            db, batch.paper_id, rules, active_keys, per_section_count
        )
    except ValueError:
        raise EligibilityError("paper_pool_insufficient")
    if not selected_qs:
        raise EligibilityError("paper_pool_insufficient")

    built = build_attempt_content(
        db,
        paper_id=batch.paper_id,
        questions=selected_qs,
        duration_minutes=int(policy.get("duration_minutes") or 0),
        total_score=int(policy.get("total_score") or 0),
        draw_rules=rules,
        section_labels=labels,
        section_order=ordered,
        anti_cheat_level=policy.get("anti_cheat_level") or "strict",
    )

    attempt = ExamAttempt(
        candidate_name=user.full_name,
        candidate_phone=user.phone,
        token=token_urlsafe(32),
        paper_id=batch.paper_id,
        user_id=user.id,
        source="employee",
        assignment_id=locked.id,
        attempt_no=_next_attempt_no(db, locked.id),
        question_order=built["question_order"],
        content_snapshot=built["content_snapshot"],
        question_scores=built["question_scores"],
        question_miss_scores=built["question_miss_scores"],
        option_orders=built["option_orders"],
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    return attempt


def submit(db: Session, attempt: ExamAttempt) -> ExamAttempt:
    """交卷:复用候选人/员工共用的 `grading.finalize_attempt`。

    幂等守卫:已是终态(非 in_progress)说明已经交过卷,直接原样返回,不再调用
    `finalize_attempt`——否则二次提交会覆盖 `submitted_at`/`duration_seconds`
    (同 router.py::submit_exam 的早退守卫)。
    """
    if attempt.status != "in_progress":
        return attempt
    grading.finalize_attempt(db, attempt)
    db.commit()
    db.refresh(attempt)
    return attempt


def finalize_if_expired(db: Session, assignment: ExamAssignment, attempt: ExamAttempt) -> bool:
    """员工侧超时结算(设计 §6.3):按 `assignments.effective_deadline` 而非试卷时长判超时。

    返回 True 表示本次发生了自动结算。
    """
    if attempt.status != "in_progress":
        return False
    deadline = assignments_svc.effective_deadline(assignment, attempt)
    if datetime.now() <= deadline:
        return False
    grading.finalize_attempt(db, attempt, submitted_at=deadline)
    db.commit()
    db.refresh(attempt)
    return True
