"""组长 / 管理员的团队 16 型分布(`/api/mbti/team/*`)—— 全只读。

范围每次请求由服务端从登录态现算,**不接受任何客户端传入的 user_id /
department_id**:没有这类 query 参数,也就没有越权面。

范围口径直接复用 [`exam.team_router.resolve_scope`](../exam/team_router.py):
admin → 全公司;组长 → 本部门及子部门递归;其他人 → 空集(前端据此不渲染这一块)。

> 为什么复用而不是自己再写一套递归:两处若各算一套,组长在「我的团队」看到的人
> 和在「团队分布」看到的人会对不上,而这种不一致极难被发现。代价是 mbti 单向
> 依赖 exam 的一个纯函数(exam 不反向依赖 mbti,无循环)。
"""
from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from exam.team_router import TeamScope, resolve_scope
from mbti import instrument
from mbti.models import MbtiAttempt
from portal.menu_access import require_menu

router = APIRouter(prefix="/api/mbti/team", tags=["MBTI 测评 · 团队"])



require_exam_menu = require_menu("online_exam")


ALL_TYPES: list[str] = [
    "ISTJ", "ISFJ", "INFJ", "INTJ",
    "ISTP", "ISFP", "INFP", "INTP",
    "ESTP", "ESFP", "ENFP", "ENTP",
    "ESTJ", "ESFJ", "ENFJ", "ENTJ",
]


def _scope_label(scope: TeamScope, member_count: int) -> str:
    if scope.kind == "all":
        return "全部员工"
    if scope.kind == "group":
        return f"本部门及子部门 · {member_count} 人"
    return "无可见团队"


@router.get("/distribution")
def team_distribution(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
    _: User = Depends(require_exam_menu),
):
    """范围内每个人**最近一次已交卷**的类型,聚合成 16 格分布。

    只算最新一次:同一个人重测多次时,老结果不该继续参与团队画像。
    """
    scope = resolve_scope(db, user)

    if scope.empty:
        return {
            "scope_kind": scope.kind,
            "scope_label": _scope_label(scope, 0),
            "member_count": 0,
            "tested_count": 0,
            "types": [{"type_code": t, "count": 0, "members": []} for t in ALL_TYPES],
            "untested": [],
            "attribution": instrument.ATTRIBUTION,
        }

    members_q = db.query(User.id, User.full_name, User.username)
    if not scope.unrestricted:
        members_q = members_q.filter(User.id.in_(scope.member_ids))
    members = members_q.all()
    name_of = {m.id: (m.full_name or m.username or f"用户 {m.id}") for m in members}

    
    latest_q = (
        db.query(func.max(MbtiAttempt.id))
        .filter(MbtiAttempt.status == "submitted", MbtiAttempt.user_id.isnot(None))
        .group_by(MbtiAttempt.user_id)
    )
    if not scope.unrestricted:
        latest_q = latest_q.filter(MbtiAttempt.user_id.in_(scope.member_ids))
    latest_ids = [row[0] for row in latest_q.all()]

    buckets: dict[str, list[dict]] = {t: [] for t in ALL_TYPES}
    tested_user_ids: set[int] = set()
    if latest_ids:
        rows = (
            db.query(MbtiAttempt.user_id, MbtiAttempt.type_code)
            .filter(MbtiAttempt.id.in_(latest_ids))
            .all()
        )
        for uid, type_code in rows:
            
            if uid not in name_of:
                continue
            tested_user_ids.add(uid)
            if type_code in buckets:
                buckets[type_code].append({"user_id": uid, "name": name_of[uid]})

    for members_in_type in buckets.values():
        members_in_type.sort(key=lambda m: m["name"])

    untested = sorted(
        [{"user_id": uid, "name": nm} for uid, nm in name_of.items()
         if uid not in tested_user_ids],
        key=lambda m: m["name"],
    )

    return {
        "scope_kind": scope.kind,
        "scope_label": _scope_label(scope, len(name_of)),
        "member_count": len(name_of),
        "tested_count": len(tested_user_ids),
        "types": [
            {"type_code": t, "count": len(buckets[t]), "members": buckets[t]}
            for t in ALL_TYPES
        ],
        "untested": untested,
        "attribution": instrument.ATTRIBUTION,
    }
