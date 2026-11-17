"""DISC 测评管理端点(隶属「人事管理」菜单 hr)。"""
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database import get_db
from auth.models import User
from disc.models import DiscAttempt
from disc import instrument

router = APIRouter(prefix="/api/disc-admin", tags=["DISC 测评管理"])

from portal.menu_access import require_menu

require_admin = require_menu("hr")


def _row_brief(r: DiscAttempt) -> dict:
    return {
        "id": r.id,
        "candidate_name": r.candidate_name,
        "candidate_phone": r.candidate_phone,
        "started_at": r.started_at,
        "submitted_at": r.submitted_at,
        "duration_seconds": r.duration_seconds,
        "score_d": r.score_d,
        "score_i": r.score_i,
        "score_s": r.score_s,
        "score_c": r.score_c,
        "primary_type": r.primary_type,
        "secondary_type": r.secondary_type,
        "status": r.status,
    }


@router.get("/records")
def list_records(
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    q = db.query(DiscAttempt)
    if status:
        q = q.filter(DiscAttempt.status == status)
    if keyword:
        kw = f"%{keyword}%"
        q = q.filter(
            (DiscAttempt.candidate_name.like(kw)) | (DiscAttempt.candidate_phone.like(kw))
        )
    rows = q.order_by(DiscAttempt.id.desc()).limit(500).all()
    return [_row_brief(r) for r in rows]


@router.get("/records/{rid}")
def record_detail(
    rid: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    attempt = db.query(DiscAttempt).filter(DiscAttempt.id == rid).first()
    if not attempt:
        raise HTTPException(404, "记录不存在")

    
    saved = {
        a.group_no: (a.values if isinstance(a.values, dict) else {})
        for a in attempt.answers
    }
    
    groups = []
    answered_groups = 0
    for i, group in enumerate(instrument.GROUPS):
        gno = i + 1
        pick = saved.get(gno) or {}
        most, least = pick.get("most"), pick.get("least")
        answered = most is not None and least is not None
        if answered:
            answered_groups += 1
        items = []
        for idx, (zh, en, dim) in enumerate(group):
            role = "most" if idx == most else ("least" if idx == least else None)
            items.append({"zh": zh, "en": en, "dim": dim, "role": role})
        groups.append({"no": gno, "answered": answered, "items": items})

    out = _row_brief(attempt)
    out.update({
        "ip": attempt.ip,
        "user_agent": attempt.user_agent,
        "answered_groups": answered_groups,
        "total_groups": instrument.GROUP_COUNT,
        "groups": groups,
    })
    return out


@router.delete("/records/{rid}")
def delete_record(
    rid: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    attempt = db.query(DiscAttempt).filter(DiscAttempt.id == rid).first()
    if not attempt:
        raise HTTPException(404, "记录不存在")
    db.delete(attempt)
    db.commit()
    return {"success": True}
