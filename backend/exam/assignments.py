"""员工指派服务 — 展开目标 / 建批次 / 取消(§6.1)+ 派生状态与开考资格(§6.2-6.6)。

router 只做薄封装,业务在这里,便于单测(sqlite 内存库)。
部门成员解析(含递归子部门)复用自 `auth/department.py::get_department_users` 的逻辑,
但不导入该 HTTP handler,避免服务层依赖 FastAPI 路由模块。

派生状态 / 开考资格层只读批次冻结的 `policy_snapshot`,不读管理员后来改过的当前试卷
(试卷 `active` 除外 —— 只有它按当前值实时校验,停用试卷即时挡住新开考,详见 §6.2)。
`audience` **不**参与实时校验:它在建批次时校验一次即冻结(§6.2 步骤 3)。否则管理员
事后改受众,会把已发出的合法批次静默作废。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session, load_only

from auth.models import Department, User
from exam import papers
from exam.models import ExamAssignment, ExamAssignmentBatch, ExamAttempt, ExamPaper


def capture_policy_snapshot(paper: ExamPaper) -> dict:
    """冻结试卷当前的抽题/时长/及格/重考/成绩/反作弊配置,写入批次时保存。"""
    return {
        "duration_minutes": paper.duration_minutes,
        "total_score": paper.total_score,
        "per_section_count": paper.per_section_count,
        "draw_rules": paper.draw_rules,
        "pass_score": paper.pass_score,
        "max_attempts": paper.max_attempts,
        "retake_interval_days": paper.retake_interval_days,
        "score_rule": paper.score_rule,
        "anti_cheat_level": paper.anti_cheat_level,
    }


def _department_and_descendant_ids(db: Session, department_id: int) -> List[int]:
    """department_id 自身 + 所有递归子部门 id(BFS)。镜像 auth/department.py 的写法。

    父子边**一次查完**再在内存里走树:原先每 pop 一个部门发一条 SELECT,顶层组长在
    31 个部门的树上要 35 条 SQL,而 /scope、/assignments、/claimed-attempts 各自
    resolve_scope 一次 —— 点开一次页签就是三位数。部门表只有几十行,整表取两列更便宜,
    且查询数与树深/树宽无关(恒 1 条)。

    visited 集合仍然保留:部门数据可能成环(如 A.parent=B, B.parent=A),没有它
    BFS 会在环上无限打转。
    """
    children_by_parent: dict = {}
    for cid, pid in db.query(Department.id, Department.parent_id).all():
        children_by_parent.setdefault(pid, []).append(cid)

    dept_ids = [department_id]
    visited = {department_id}
    queue = [department_id]
    while queue:
        cur = queue.pop(0)
        for cid in children_by_parent.get(cur, ()):
            if cid in visited:
                continue
            visited.add(cid)
            dept_ids.append(cid)
            queue.append(cid)
    return dept_ids


def _resolve_targets(
    db: Session, user_ids: Optional[List[int]], department_ids: Optional[List[int]]
) -> Tuple[List[int], List[User]]:
    """展开显式员工 + 各部门(含递归子部门)当前成员。

    返回 (raw_ids, active_users):
    - raw_ids:未去重的原始 id 序列(显式 + 逐部门解析),用于统计重叠去重数。
    - active_users:按 raw_ids 首次出现顺序去重后,只保留 is_active 的用户对象。
    """
    raw_ids: List[int] = list(user_ids or [])
    for department_id in (department_ids or []):
        dept_and_desc = _department_and_descendant_ids(db, department_id)
        rows = (
            db.query(User.id)
            .filter(User.departments.any(Department.id.in_(dept_and_desc)))
            .all()
        )
        raw_ids.extend(r[0] for r in rows)

    dedup_ids = list(dict.fromkeys(raw_ids))
    if not dedup_ids:
        return raw_ids, []

    found = (
        db.query(User)
        .filter(User.id.in_(dedup_ids), User.is_active.is_(True))
        .all()
    )
    by_id = {u.id: u for u in found}
    active_users = [by_id[uid] for uid in dedup_ids if uid in by_id]
    return raw_ids, active_users


def expand_targets(
    db: Session, user_ids: List[int], department_ids: List[int]
) -> List[User]:
    """解析显式员工 + 所选部门(含递归子部门)的当前有效成员,按 id 去重,只含启用用户。"""
    _, active_users = _resolve_targets(db, user_ids, department_ids)
    return active_users


def _validate_assignable(paper: ExamPaper) -> None:
    """试卷是否可用于员工指派。create_batch 与 preview_targets 共用同一套校验与文案。"""
    if paper.audience not in ("employee", "both"):
        raise ValueError("试卷受众不支持员工指派")
    if not paper.active:
        raise ValueError("试卷已停用,不能创建指派")


def _overlap_deduped_count(raw_ids: List[int]) -> int:
    """显式员工与部门展开重叠、被去重掉的人次(= 原始序列长度 - 去重后长度)。"""
    return len(raw_ids) - len(dict.fromkeys(raw_ids))


def create_batch(
    db: Session,
    *,
    paper: ExamPaper,
    user_ids: List[int],
    department_ids: List[int],
    due_at: Optional[datetime],
    actor_id: int,
) -> Tuple[ExamAssignmentBatch, int, int]:
    """校验试卷受众且启用 → 展开目标 → 一个事务写批次 + 全部个人指派。

    返回 (batch, applicable_count, overlap_deduped_count)。
    """
    _validate_assignable(paper)

    raw_ids, active_users = _resolve_targets(db, user_ids, department_ids)
    if not active_users:
        raise ValueError("展开后应考人数为空")

    overlap_deduped_count = _overlap_deduped_count(raw_ids)

    explicit_users = (
        db.query(User).filter(User.id.in_(user_ids or [])).all() if user_ids else []
    )
    explicit_departments = (
        db.query(Department).filter(Department.id.in_(department_ids or [])).all()
        if department_ids
        else []
    )

    batch = ExamAssignmentBatch(
        paper_id=paper.id,
        due_at=due_at,
        target_snapshot={
            "users": [{"id": u.id, "name": u.full_name} for u in explicit_users],
            "departments": [{"id": d.id, "name": d.name} for d in explicit_departments],
        },
        policy_snapshot=capture_policy_snapshot(paper),
        assigned_by=actor_id,
    )
    db.add(batch)
    db.flush()  

    for u in active_users:
        db.add(ExamAssignment(batch_id=batch.id, user_id=u.id))

    db.commit()
    db.refresh(batch)
    return batch, len(active_users), overlap_deduped_count


def cancel_batch(db: Session, batch_id: int, actor_id: int) -> ExamAssignmentBatch:
    """整批取消:置 status='canceled' + canceled_at/by。不影响已 in_progress 的答卷续答。"""
    batch = db.query(ExamAssignmentBatch).filter(ExamAssignmentBatch.id == batch_id).first()
    if batch is None:
        raise ValueError("指派批次不存在")
    batch.status = "canceled"
    batch.canceled_at = datetime.now()
    batch.canceled_by = actor_id
    db.commit()
    db.refresh(batch)
    return batch


def cancel_assignment(db: Session, assignment_id: int, actor_id: int) -> ExamAssignment:
    """取消单条个人指派:置 canceled_at/by。"""
    assignment = db.query(ExamAssignment).filter(ExamAssignment.id == assignment_id).first()
    if assignment is None:
        raise ValueError("个人指派不存在")
    assignment.canceled_at = datetime.now()
    assignment.canceled_by = actor_id
    db.commit()
    db.refresh(assignment)
    return assignment






class StatusContext:
    """一页指派的批次 / 试卷 / attempts 预取结果(消除 assignment_status 的 N+1)。

    只是给 `_get_batch` / `_paper_for_batch` / `_attempts_for` 提供一层查表命中,
    **不复制任何状态判定逻辑** —— 判定仍然只有 `assignment_status` 一份实现(设计 §9)。
    未命中(比如传进来的 assignment 不在预取集合里)自动回退到逐条查库。
    """

    def __init__(self, batches: dict, papers: dict, attempts: dict):
        self.batches = batches            
        self.papers = papers              
        self.attempts = attempts          



_IN_CHUNK = 500


def _chunks(seq: List[int]):
    for i in range(0, len(seq), _IN_CHUNK):
        yield seq[i:i + _IN_CHUNK]


def preload_status_context(db: Session, assignment_rows: List[ExamAssignment]) -> StatusContext:
    """把这一页指派要用到的批次 / 试卷 / attempts 一次性成组取出。

    attempts 用 `load_only` 只取派生状态需要的列 —— `content_snapshot`(整份冻结试卷)
    绝不能为了算状态被拖出库。
    """
    if not assignment_rows:
        return StatusContext({}, {}, {})

    batch_ids = sorted({a.batch_id for a in assignment_rows if a.batch_id is not None})
    batches: dict = {}
    for part in _chunks(batch_ids):
        for b in db.query(ExamAssignmentBatch).filter(ExamAssignmentBatch.id.in_(part)).all():
            batches[b.id] = b

    paper_ids = sorted({b.paper_id for b in batches.values() if b.paper_id is not None})
    papers_by_id: dict = {}
    for part in _chunks(paper_ids):
        for p in db.query(ExamPaper).filter(ExamPaper.id.in_(part)).all():
            papers_by_id[p.id] = p

    assignment_ids = sorted({a.id for a in assignment_rows})
    attempts: dict = {aid: [] for aid in assignment_ids}
    for part in _chunks(assignment_ids):
        rows = (
            db.query(ExamAttempt)
            .options(load_only(
                ExamAttempt.assignment_id, ExamAttempt.attempt_no, ExamAttempt.status,
                ExamAttempt.score_total, ExamAttempt.submitted_at, ExamAttempt.started_at,
            ))
            .filter(ExamAttempt.assignment_id.in_(part))
            .order_by(ExamAttempt.attempt_no.asc(), ExamAttempt.id.asc())
            .all()
        )
        for at in rows:
            attempts.setdefault(at.assignment_id, []).append(at)
    return StatusContext(batches, papers_by_id, attempts)


def _get_batch(
    db: Session, assignment: ExamAssignment, ctx: Optional[StatusContext] = None
) -> ExamAssignmentBatch:
    if ctx is not None and assignment.batch_id in ctx.batches:
        return ctx.batches[assignment.batch_id]
    return db.query(ExamAssignmentBatch).filter(ExamAssignmentBatch.id == assignment.batch_id).first()


def _paper_for_batch(
    db: Session, batch: ExamAssignmentBatch, ctx: Optional[StatusContext] = None
) -> Optional[ExamPaper]:
    if ctx is not None and batch.paper_id in ctx.papers:
        return ctx.papers[batch.paper_id]
    return db.query(ExamPaper).filter(ExamPaper.id == batch.paper_id).first()


def _attempts_for(
    db: Session, assignment: ExamAssignment, ctx: Optional[StatusContext] = None
) -> List[ExamAttempt]:
    """该指派下全部 attempt,按 attempt_no(次之 id)升序排列 —— 末项即"最新一次"。"""
    if ctx is not None and assignment.id in ctx.attempts:
        return ctx.attempts[assignment.id]
    return (
        db.query(ExamAttempt)
        .filter(ExamAttempt.assignment_id == assignment.id)
        .order_by(ExamAttempt.attempt_no.asc(), ExamAttempt.id.asc())
        .all()
    )


def _last_submitted_at(attempts: List[ExamAttempt]) -> Optional[datetime]:
    submitted = [a.submitted_at for a in attempts if a.submitted_at is not None]
    return max(submitted) if submitted else None


def _has_on_time_submission(attempts: List[ExamAttempt], due_at: datetime) -> bool:
    """[决策 #4]:submitted_at <= due_at 算按时提交(被自动结算到 due_at 的边界值也算)。"""
    return any(a.submitted_at is not None and a.submitted_at <= due_at for a in attempts)


def _new_start_check(
    assignment: ExamAssignment,
    batch: ExamAssignmentBatch,
    paper: Optional[ExamPaper],
    attempts: List[ExamAttempt],
    now: datetime,
) -> Tuple[bool, Optional[str], Optional[datetime]]:
    """"新开考"前置校验(设计 §6.2 步骤 2-4 + 6-7;不含 owner/续答/池容量)。

    返回 (can_start, code, next_attempt_at)。
    """
    if batch.status == "canceled" or assignment.canceled_at is not None:
        return False, "assignment_canceled", None
    if paper is None or not paper.active:
        return False, "paper_inactive", None
    if batch.due_at is not None and now > batch.due_at:
        return False, "assignment_expired", None

    policy = batch.policy_snapshot or {}
    max_attempts = int(policy.get("max_attempts") or 0)
    if max_attempts != 0 and len(attempts) >= max_attempts:
        return False, "attempts_exhausted", None

    interval_days = int(policy.get("retake_interval_days") or 0)
    if interval_days > 0:
        last_submitted = _last_submitted_at(attempts)
        if last_submitted is not None:
            next_attempt_at = last_submitted + timedelta(days=interval_days)
            if now < next_attempt_at:
                return False, "retake_not_ready", next_attempt_at

    return True, None, None


def _check_pool_capacity(db: Session, batch: ExamAssignmentBatch) -> bool:
    """按批次冻结的 draw_rules 校验当前有效题池是否仍足够(设计 §6.2 步骤 8)。

    读的是批次冻结的 policy_snapshot,不是试卷当前 draw_rules。
    """
    rules = (batch.policy_snapshot or {}).get("draw_rules") or []
    return papers.draw_rules_capacity_ok(db, batch.paper_id, rules)


def effective_deadline(assignment, attempt) -> datetime:
    """员工 attempt 的有效截止时间(设计 §6.3):

        min(attempt.started_at + policy.duration_minutes, batch.due_at)

    无 due_at 时只用时长。纯函数,不查库 —— `assignment` 需已带 `.batch`
    (ExamAssignmentBatch 或读 policy_snapshot/due_at 的等价对象)。
    """
    policy = assignment.batch.policy_snapshot or {}
    duration_minutes = int(policy.get("duration_minutes") or 0)
    deadline = attempt.started_at + timedelta(minutes=duration_minutes)
    due_at = assignment.batch.due_at
    if due_at is not None:
        return min(deadline, due_at)
    return deadline


def _effective_attempt_from(
    attempts: List[ExamAttempt], batch: ExamAssignmentBatch
) -> Optional[ExamAttempt]:
    """有效成绩背后的那一份答卷(唯一实现,供 effective_score / assignment_status 共用)。

    highest = 已 graded 中 score_total 最高的一份(同分取更早的一次,`max` 取首个最大值);
    latest = 最新一份 graded(`attempts` 已按 attempt_no/id 升序,末项即最新)。
    """
    graded = [a for a in attempts if a.status == "graded"]
    if not graded:
        return None
    if (batch.policy_snapshot or {}).get("score_rule", "highest") == "latest":
        return graded[-1]
    return max(graded, key=lambda a: int(a.score_total or 0))


def _effective_score_from(
    attempt: Optional[ExamAttempt], batch: ExamAssignmentBatch
) -> Optional[int]:
    if attempt is None:
        return None
    if (batch.policy_snapshot or {}).get("score_rule", "highest") == "latest":
        return attempt.score_total
    return int(attempt.score_total or 0)


def effective_attempt(
    db: Session, assignment: ExamAssignment, ctx: Optional[StatusContext] = None
) -> Optional[ExamAttempt]:
    """按批次冻结的 score_rule 选出「有效成绩来自哪一份答卷」。没有已判分答卷时返回 None。"""
    batch = _get_batch(db, assignment, ctx)
    return _effective_attempt_from(_attempts_for(db, assignment, ctx), batch)


def effective_score(
    db: Session, assignment: ExamAssignment, ctx: Optional[StatusContext] = None
) -> Optional[int]:
    """按批次冻结的 score_rule 计算有效成绩(设计 §6.4)。

    highest = 已 graded 中最高 score_total;latest = 最新一份 graded 的 score_total。
    没有任何已判分答卷时返回 None。
    """
    batch = _get_batch(db, assignment, ctx)
    return _effective_score_from(
        _effective_attempt_from(_attempts_for(db, assignment, ctx), batch), batch
    )


def assignment_status(
    db: Session, assignment: ExamAssignment, ctx: Optional[StatusContext] = None
) -> dict:
    """派生个人指派状态(设计 §6.6)。状态不落库,统一从批次/截止时间/attempts 现算。

    `ctx` 传入 `preload_status_context()` 的结果时走预取(批量列表页用),不传则逐条查库。
    两条路径共用同一份判定代码,结论必然一致。
    """
    batch = _get_batch(db, assignment, ctx)
    paper = _paper_for_batch(db, batch, ctx)
    attempts = _attempts_for(db, assignment, ctx)
    attempts_used = len(attempts)
    policy = batch.policy_snapshot or {}
    max_attempts = int(policy.get("max_attempts") or 0)
    attempts_remaining = None if max_attempts == 0 else max(0, max_attempts - attempts_used)
    pass_score = policy.get("pass_score")
    now = datetime.now()

    is_canceled = batch.status == "canceled" or assignment.canceled_at is not None
    in_progress = next((a for a in attempts if a.status == "in_progress"), None)
    eff_attempt = _effective_attempt_from(attempts, batch)
    eff_score = _effective_score_from(eff_attempt, batch)
    passed = None if pass_score is None or eff_score is None else eff_score >= pass_score

    if is_canceled:
        
        status = "canceled"
        can_start, blocked_reason, next_attempt_at = False, "assignment_canceled", None
    elif in_progress is not None:
        status = "in_progress"
        can_start, blocked_reason, next_attempt_at = False, None, None
    else:
        can_start, blocked_reason, next_attempt_at = _new_start_check(assignment, batch, paper, attempts, now)
        latest = attempts[-1] if attempts else None
        due_passed = batch.due_at is not None and now > batch.due_at
        if latest is not None and latest.status == "submitted":
            status = "grading"
        elif eff_score is not None:
            if pass_score is None:
                status = "completed"
            elif passed:
                status = "passed"
            else:
                attempts_exhausted = max_attempts != 0 and attempts_used >= max_attempts
                status = "failed_final" if (attempts_exhausted or due_passed) else "failed_retryable"
        elif due_passed and not _has_on_time_submission(attempts, batch.due_at):
            status = "expired"
        else:
            status = "not_started"

    return {
        "status": status,
        "can_start": can_start,
        "can_resume": in_progress is not None,
        "blocked_reason": blocked_reason,
        "next_attempt_at": next_attempt_at,
        "attempts_used": attempts_used,
        "attempts_remaining": attempts_remaining,
        "effective_score": eff_score,
        
        
        "effective_attempt_id": eff_attempt.id if eff_attempt is not None else None,
        "passed": passed,
    }


def eligibility(db: Session, assignment: ExamAssignment, user: User) -> dict:
    """开考前置校验(设计 §6.2),供员工端 start 接口用。

    `code` 为 None 表示可开考/可续答;否则为设计 §7.3 的稳定错误码字符串,供路由映射 HTTP。
    owner 不匹配时返回 `"not_found"`(设计:资源不属于当前员工统一 404,不是 409)。
    """
    if assignment.user_id != user.id:
        return {
            "can_start": False, "can_resume": False, "code": "not_found",
            "next_attempt_at": None, "existing_attempt_id": None,
            "attempts_used": 0, "attempts_remaining": None,
        }

    batch = _get_batch(db, assignment)
    paper = _paper_for_batch(db, batch)
    attempts = _attempts_for(db, assignment)
    attempts_used = len(attempts)
    max_attempts = int((batch.policy_snapshot or {}).get("max_attempts") or 0)
    attempts_remaining = None if max_attempts == 0 else max(0, max_attempts - attempts_used)

    in_progress = next((a for a in attempts if a.status == "in_progress"), None)
    if in_progress is not None:
        
        return {
            "can_start": False, "can_resume": True, "code": None,
            "next_attempt_at": None, "existing_attempt_id": in_progress.id,
            "attempts_used": attempts_used, "attempts_remaining": attempts_remaining,
        }

    now = datetime.now()
    can_start, code, next_attempt_at = _new_start_check(assignment, batch, paper, attempts, now)
    if can_start and not _check_pool_capacity(db, batch):
        can_start, code = False, "paper_pool_insufficient"

    return {
        "can_start": can_start, "can_resume": False, "code": code,
        "next_attempt_at": next_attempt_at, "existing_attempt_id": None,
        "attempts_used": attempts_used, "attempts_remaining": attempts_remaining,
    }









UNFINISHED_STATUSES = frozenset({"not_started", "in_progress", "grading", "failed_retryable"})


UNFINISHED_SAMPLE_LIMIT = 20


def _unfinished_same_paper(
    db: Session, paper_id: int, users: List[User]
) -> Tuple[int, List[dict]]:
    """这批人里,谁在同一套卷上还挂着没走完的指派。

    返回 (人数, 明细)。状态口径直接复用 `assignment_status`,不另立一套判断规则。
    一人在同卷有多条未完成指派时只记一次(取 id 最大的那条,即最近一次),
    所以返回的是**人数**,不是指派条数。
    """
    if not users:
        return 0, []
    by_id = {u.id: u for u in users}
    rows = (
        db.query(ExamAssignment, ExamAssignmentBatch.due_at)
        .join(ExamAssignmentBatch, ExamAssignmentBatch.id == ExamAssignment.batch_id)
        .filter(
            ExamAssignmentBatch.paper_id == paper_id,
            ExamAssignment.user_id.in_(by_id.keys()),
        )
        .order_by(ExamAssignment.id.desc())
        .all()
    )
    hits: List[dict] = []
    seen_users: set = set()
    for assignment, due_at in rows:
        if assignment.user_id in seen_users:
            continue
        derived = assignment_status(db, assignment)
        if derived["status"] not in UNFINISHED_STATUSES:
            continue
        seen_users.add(assignment.user_id)
        hits.append({
            "user_id": assignment.user_id,
            "user_name": by_id[assignment.user_id].full_name or "",
            "assignment_id": assignment.id,
            "batch_id": assignment.batch_id,
            "status": derived["status"],
            "due_at": due_at,
        })
    return len(hits), hits[:UNFINISHED_SAMPLE_LIMIT]


def preview_targets(
    db: Session,
    *,
    paper: ExamPaper,
    user_ids: List[int],
    department_ids: List[int],
) -> dict:
    """新建指派的只读预演 —— 和 create_batch 同一套校验与展开,但**不写任何行**。

    受众/停用校验(`_validate_assignable`)和展开去重(`_resolve_targets`)都与
    create_batch 共用,保证预览数字和真正提交后的数字同口径(设计 §9:展开逻辑单一实现)。

    与 create_batch 的唯一口径差异:展开为空**不是错误**,返回 applicable_count=0。
    预览就是要让管理员看到「这么选下去 0 个人」,报 400 反而把这个信息丢了;
    真正提交时 create_batch 仍然拒绝空指派。
    """
    _validate_assignable(paper)
    raw_ids, active_users = _resolve_targets(db, user_ids, department_ids)
    unfinished_count, unfinished = _unfinished_same_paper(db, paper.id, active_users)
    return {
        "applicable_count": len(active_users),
        "overlap_deduped_count": _overlap_deduped_count(raw_ids),
        "unfinished_same_paper_count": unfinished_count,
        "unfinished_same_paper": unfinished,
    }
