"""组长 / 管理员的团队成绩端点(`/api/exam/team/*`)—— 全只读。

范围(scope)每次请求由服务端从登录态现算,**不接受任何客户端传入的 user_id /
department_id**:没有这类 query 参数,也就没有越权面。

    admin                      -> scope_kind="all",   member_ids=None(不限)
    组长(head_user_ids 命中)-> scope_kind="group", member_ids=递归部门成员
    其它人                     -> scope_kind="none",  空集,一律返回空

⚠️ 不要用 `auth.dept_head.get_member_ids_under_user_as_head` 当范围:它对**非组长**
返回 `{user.id}`(见该函数 line 69-70),会把每个普通员工静默变成「一人团队」而不是拒绝。
本模块先判 `get_head_dept_ids` 是否为空,再展开。

递归口径复用 `exam.assignments._department_and_descendant_ids` + `User.departments.any(...)`
—— 与建指派时 `_resolve_targets` 展开部门的写法逐字一致,保证「组长看到的人」和「指派
落到的人」是同一批,不另立一套递归。

本模块**绝不**调用任何结算 / 判分路径(admin_router 的列表接口会 `_settle_expired_attempt`,
那会让「谁先打开页面谁定 submitted_at」)。团队视图只读,不写库。
"""
from __future__ import annotations

from typing import List, Optional, Set

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from auth.dept_head import get_head_dept_ids
from auth.models import Department, User
from auth.utils import is_admin
from database import get_db
from exam import assignments as assignments_svc
from exam.models import ExamAssignment, ExamAttempt, ExamPaper
from exam.review import build_attempt_review
from portal.menu_access import require_menu

router = APIRouter(prefix="/api/exam/team", tags=["团队考试成绩"])




require_exam_menu = require_menu("online_exam")

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200



STATUS_SCAN_LIMIT = 1000














_SNAPSHOT_PAPER_NAME = ExamAttempt.content_snapshot["paper"]["name"].as_string().label(
    "snapshot_paper_name"
)


class TeamScope:
    """一次请求的可见范围。

    `member_ids is None` 表示不设限(admin);否则是明确的 user_id 集合,
    空集意味着「什么都看不到」(非组长)。
    """

    def __init__(self, kind: str, member_ids: Optional[Set[int]], dept_ids: List[int]):
        self.kind = kind
        self.member_ids = member_ids
        self.dept_ids = dept_ids

    @property
    def unrestricted(self) -> bool:
        return self.member_ids is None

    @property
    def empty(self) -> bool:
        return self.member_ids is not None and not self.member_ids


def resolve_scope(db: Session, user: User) -> TeamScope:
    """从登录态算出可见范围。唯一的范围来源,四个端点共用。"""
    if is_admin(user):
        return TeamScope("all", None, [])

    head_dept_ids = get_head_dept_ids(user, db)
    if not head_dept_ids:
        
        return TeamScope("none", set(), [])

    dept_ids: List[int] = []
    seen: Set[int] = set()
    for did in head_dept_ids:
        for d in assignments_svc._department_and_descendant_ids(db, did):
            if d not in seen:
                seen.add(d)
                dept_ids.append(d)

    
    
    
    
    rows = (
        db.query(User.id)
        .filter(User.departments.any(Department.id.in_(dept_ids)))
        .all()
    )
    return TeamScope("group", {r[0] for r in rows}, dept_ids)


def _scope_label(scope: TeamScope, member_count: int) -> str:
    if scope.kind == "all":
        return "全部员工"
    if scope.kind == "group":
        return f"本部门及子部门 · {member_count} 人"
    return "无可见团队"


def _member_count(db: Session, scope: TeamScope) -> int:
    if scope.unrestricted:
        return db.query(User.id).count()
    return len(scope.member_ids or set())


def _paginate(page: int, page_size: int) -> tuple:
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE_SIZE, max(1, int(page_size or DEFAULT_PAGE_SIZE)))
    return page, page_size, (page - 1) * page_size


def _user_name_map(db: Session, user_ids) -> dict:
    ids = {u for u in user_ids if u is not None}
    if not ids:
        return {}
    rows = db.query(User.id, User.full_name, User.username).filter(User.id.in_(ids)).all()
    return {r[0]: (r[1] or r[2] or "") for r in rows}




@router.get("/scope")
def get_team_scope(
    current_user: User = Depends(require_exam_menu),
    db: Session = Depends(get_db),
):
    """前端 mount 时调一次,决定是否渲染团队成绩页签。"""
    scope = resolve_scope(db, current_user)
    count = _member_count(db, scope)
    return {
        "scope_kind": scope.kind,
        "scope_label": _scope_label(scope, count),
        "member_count": count,
    }




def _serialize_team_assignment(
    db: Session,
    assignment: ExamAssignment,
    paper_names: dict,
    user_names: dict,
    ctx: Optional[assignments_svc.StatusContext] = None,
) -> dict:
    batch = assignment.batch
    policy = batch.policy_snapshot or {}
    
    status = assignments_svc.assignment_status(db, assignment, ctx)
    attempts = assignments_svc._attempts_for(db, assignment, ctx)
    return {
        "assignment_id": assignment.id,
        "batch_id": batch.id,
        "user_id": assignment.user_id,
        "user_name": user_names.get(assignment.user_id, ""),
        "paper_id": batch.paper_id,
        "paper_name": paper_names.get(batch.paper_id, ""),
        "due_at": batch.due_at,
        "duration_minutes": policy.get("duration_minutes"),
        "total_score": policy.get("total_score"),
        "pass_score": policy.get("pass_score"),
        "max_attempts": policy.get("max_attempts"),
        "score_rule": policy.get("score_rule"),
        
        
        "status": status["status"],
        "attempts_used": status["attempts_used"],
        "attempts_remaining": status["attempts_remaining"],
        "effective_score": status["effective_score"],
        
        
        
        "effective_attempt_id": status["effective_attempt_id"],
        "attempts": [
            {
                "attempt_id": a.id,
                "attempt_no": a.attempt_no,
                "status": a.status,
                "score_total": a.score_total,
                
                "reviewable": a.status != "in_progress",
            }
            for a in attempts
        ],
        "passed": status["passed"],
    }


@router.get("/assignments")
def list_team_assignments(
    status: Optional[str] = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    current_user: User = Depends(require_exam_menu),
    db: Session = Depends(get_db),
):
    """范围内每条个人指派一行。`status` 只收窄,不放宽。

    `truncated=True` 表示带 status 过滤时扫描量撞到 `STATUS_SCAN_LIMIT` 上限,
    结果只覆盖最近 `scanned` 条指派 —— 前端必须把这句话显示出来。
    """
    scope = resolve_scope(db, current_user)
    page, page_size, offset = _paginate(page, page_size)
    empty = {"items": [], "total": 0, "page": page, "page_size": page_size,
             "scope_kind": scope.kind, "scanned": 0, "truncated": False,
             "scan_limit": STATUS_SCAN_LIMIT}
    if scope.empty:
        return empty

    q = (
        db.query(ExamAssignment)
        .options(joinedload(ExamAssignment.batch))
        .order_by(ExamAssignment.id.desc())
    )
    if not scope.unrestricted:
        q = q.filter(ExamAssignment.user_id.in_(scope.member_ids))

    truncated = False
    if status is None:
        total = q.count()
        rows = q.offset(offset).limit(page_size).all()
    else:
        
        
        
        rows = q.limit(STATUS_SCAN_LIMIT + 1).all()
        truncated = len(rows) > STATUS_SCAN_LIMIT
        rows = rows[:STATUS_SCAN_LIMIT]

    
    ctx = assignments_svc.preload_status_context(db, rows)
    paper_names = {pid: p.name for pid, p in ctx.papers.items()}
    user_names = _user_name_map(db, [a.user_id for a in rows])

    items = [_serialize_team_assignment(db, a, paper_names, user_names, ctx) for a in rows]
    if status is not None:
        items = [it for it in items if it["status"] == status]
        total = len(items)
        items = items[offset:offset + page_size]

    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "scope_kind": scope.kind, "scanned": len(rows), "truncated": truncated,
            "scan_limit": STATUS_SCAN_LIMIT}




@router.get("/claimed-attempts")
def list_team_claimed_attempts(
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    current_user: User = Depends(require_exam_menu),
    db: Session = Depends(get_db),
):
    """「认领的历史答卷」独立分组:匿名链接考完后被回填 user_id 的答卷。

    这些答卷没有指派、没有及格线、没有场次号,只有一个裸分数 —— 前端按
    「无指派 · 无及格线」标注。这里**不编造** passed。
    """
    scope = resolve_scope(db, current_user)
    page, page_size, offset = _paginate(page, page_size)
    if scope.empty:
        return {"items": [], "total": 0, "page": page, "page_size": page_size,
                "scope_kind": scope.kind}

    
    
    
    cols = (
        ExamAttempt.id, ExamAttempt.user_id, ExamAttempt.paper_id,
        ExamAttempt.submitted_at, ExamAttempt.score_total, ExamAttempt.status,
        _SNAPSHOT_PAPER_NAME,
    )
    q = db.query(*cols).filter(
        ExamAttempt.source == "interview",
        ExamAttempt.assignment_id.is_(None),
        ExamAttempt.user_id.isnot(None),
    )
    if not scope.unrestricted:
        q = q.filter(ExamAttempt.user_id.in_(scope.member_ids))
    total = q.count()
    rows = q.order_by(ExamAttempt.id.desc()).offset(offset).limit(page_size).all()

    
    
    paper_ids = {r.paper_id for r in rows if r.paper_id is not None}
    paper_names = {
        p[0]: p[1]
        for p in db.query(ExamPaper.id, ExamPaper.name).filter(ExamPaper.id.in_(paper_ids)).all()
    } if paper_ids else {}
    user_names = _user_name_map(db, [r.user_id for r in rows])
    items = [
        {
            "attempt_id": a.id,
            "user_id": a.user_id,
            "user_name": user_names.get(a.user_id, ""),
            "paper_id": a.paper_id,
            "paper_name": (a.snapshot_paper_name or "") or paper_names.get(a.paper_id, ""),
            "submitted_at": a.submitted_at,
            "score_total": a.score_total,
            "status": a.status,
            
            
            "reviewable": a.status != "in_progress",
            
            "no_assignment": True,
            "pass_score": None,
            "passed": None,
        }
        for a in rows
    ]
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "scope_kind": scope.kind}




@router.get("/attempts/{attempt_id}/review")
def review_team_attempt(
    attempt_id: int,
    current_user: User = Depends(require_exam_menu),
    db: Session = Depends(get_db),
):
    """下钻某位组员的完整复盘(含正确答案 / 评分标准 / AI 评语)。

    归属校验在 SQL 层带 `user_id IN (范围)`,不在范围内一律 404(不用 403 暴露存在性,
    与员工侧同口径)。admin 不设限。
    """
    scope = resolve_scope(db, current_user)
    if scope.empty:
        raise HTTPException(404, "考试记录不存在")

    q = db.query(ExamAttempt).filter(ExamAttempt.id == attempt_id)
    if not scope.unrestricted:
        q = q.filter(ExamAttempt.user_id.in_(scope.member_ids))
    attempt = q.first()
    if attempt is None:
        raise HTTPException(404, "考试记录不存在")
    if attempt.status == "in_progress":
        raise HTTPException(400, "考试进行中,交卷后才能查看复盘")

    user_names = _user_name_map(db, [attempt.user_id])
    data = build_attempt_review(db, attempt)
    data["user_id"] = attempt.user_id
    data["user_name"] = user_names.get(attempt.user_id, "")
    return data
