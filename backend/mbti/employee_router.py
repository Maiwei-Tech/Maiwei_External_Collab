"""员工侧登录态端点(`/api/mbti/my/*`,门户 JWT)。

**不挂菜单门** —— 与 `/api/exam/my/*` 同一条纪律:菜单只控「侧栏看不看得到入口」,
漏配菜单不能让员工做不了自己的测评。所有查询在 SQL 层直接带
`user_id == current_user.id`,非本人一律 404(不用 403 暴露资源是否存在)。
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from mbti.models import MbtiAttempt
from mbti.router import create_attempt, result_payload, start_response
from mbti.schemas import MbtiAttemptBrief, MbtiResultResponse, MbtiStartResponse

router = APIRouter(prefix="/api/mbti/my", tags=["MBTI 测评 · 员工"])


def _owned(db: Session, attempt_id: int, user: User) -> MbtiAttempt:
    attempt = (
        db.query(MbtiAttempt)
        .filter(MbtiAttempt.id == attempt_id, MbtiAttempt.user_id == user.id)
        .first()
    )
    if not attempt:
        raise HTTPException(404, "测评记录不存在")
    return attempt


@router.post("/start", response_model=MbtiStartResponse)
def start_my_test(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """开始或**继续**我的测评。

    已有未交卷的记录时直接把它连同 token 一起返回,而不是再建一条:
    这既让换设备/换浏览器能接着答(token 不必随身带),也避免半途退出攒出一堆
    永远停在 in_progress 的空记录。交完卷再点就是重测,那时才建新的一条。
    """
    existing = (
        db.query(MbtiAttempt)
        .filter(MbtiAttempt.user_id == user.id, MbtiAttempt.status == "in_progress")
        .order_by(MbtiAttempt.id.desc())
        .first()
    )
    if existing:
        return start_response(existing, existing.token)

    attempt, token = create_attempt(
        db,
        request,
        name=(user.full_name or user.username)[:50],
        phone=None,
        user_id=user.id,
    )
    return start_response(attempt, token)


@router.get("/attempts", response_model=list[MbtiAttemptBrief])
def list_my_attempts(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    rows = (
        db.query(MbtiAttempt)
        .filter(MbtiAttempt.user_id == user.id)
        .order_by(MbtiAttempt.id.desc())
        .limit(50)
        .all()
    )
    return [
        MbtiAttemptBrief(
            attempt_id=r.id,
            type_code=r.type_code,
            submitted_at=r.submitted_at,
            duration_seconds=r.duration_seconds,
            status=r.status,
        )
        for r in rows
    ]


@router.get("/attempts/{attempt_id}", response_model=MbtiResultResponse)
def get_my_result(
    attempt_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """看自己某次的结果 —— owner-scoped,不需要 X-Mbti-Token。"""
    return result_payload(_owned(db, attempt_id, user))
