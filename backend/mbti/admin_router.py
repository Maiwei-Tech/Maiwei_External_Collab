"""MBTI 测评管理端点(隶属「人事管理」菜单 hr)。

⚠️ 这些记录**不得**用于招聘、晋升、绩效或任何人事决策 —— 见
`instrument.ATTRIBUTION`,该文案随每个响应下发,前端固定展示。
MBTI 自己的技术手册就写明不得用于人事选拔。
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from mbti import instrument, scoring
from mbti.models import MbtiAttempt
from portal.menu_access import require_menu

router = APIRouter(prefix="/api/mbti-admin", tags=["MBTI 测评管理"])


require_hr = require_menu("hr")

MAX_RECORDS = 500


def _row_brief(r: MbtiAttempt) -> dict:
    return {
        "id": r.id,
        "user_id": r.user_id,
        "source": "employee" if r.user_id else "candidate",
        "candidate_name": r.candidate_name,
        "candidate_phone": r.candidate_phone,
        "started_at": r.started_at,
        "submitted_at": r.submitted_at,
        "duration_seconds": r.duration_seconds,
        "score_ie": r.score_ie,
        "score_sn": r.score_sn,
        "score_ft": r.score_ft,
        "score_jp": r.score_jp,
        "type_code": r.type_code,
        "status": r.status,
    }


@router.get("/records")
def list_records(
    status: Optional[str] = None,
    source: Optional[str] = None,        
    keyword: Optional[str] = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_hr),
):
    q = db.query(MbtiAttempt)
    if status:
        q = q.filter(MbtiAttempt.status == status)
    if source == "employee":
        q = q.filter(MbtiAttempt.user_id.isnot(None))
    elif source == "candidate":
        q = q.filter(MbtiAttempt.user_id.is_(None))
    if keyword:
        kw = f"%{keyword}%"
        q = q.filter(
            (MbtiAttempt.candidate_name.like(kw))
            | (MbtiAttempt.candidate_phone.like(kw))
            | (MbtiAttempt.type_code.like(kw))
        )
    rows = q.order_by(MbtiAttempt.id.desc()).limit(MAX_RECORDS).all()
    return {
        "items": [_row_brief(r) for r in rows],
        
        "truncated": len(rows) == MAX_RECORDS,
        "limit": MAX_RECORDS,
        "attribution": instrument.ATTRIBUTION,
    }


@router.get("/records/{rid}")
def record_detail(
    rid: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_hr),
):
    attempt = db.query(MbtiAttempt).filter(MbtiAttempt.id == rid).first()
    if not attempt:
        raise HTTPException(404, "记录不存在")

    saved = {a.item_no: a.value for a in attempt.answers}
    
    items = [
        {
            "no": it.no,
            "dim": it.dim,
            "left": {"zh": it.left_zh, "en": it.left_en},
            "right": {"zh": it.right_zh, "en": it.right_en},
            "value": saved.get(it.no),
        }
        for it in instrument.ITEMS
    ]

    if attempt.status == "submitted" and attempt.score_ie is not None:
        raw = {
            "IE": attempt.score_ie,
            "SN": attempt.score_sn,
            "FT": attempt.score_ft,
            "JP": attempt.score_jp,
        }
    else:
        raw = scoring.raw_scores(saved)
    derived = scoring.derive(raw)

    out = _row_brief(attempt)
    out.update({
        "ip": attempt.ip,
        "user_agent": attempt.user_agent,
        "answered": len(saved),
        "total_items": instrument.ITEM_COUNT,
        "raw": raw,
        "letters": derived["letters"],
        "percentages": derived["percentages"],
        "borderline": derived["borderline"],
        "items": items,
        "attribution": instrument.ATTRIBUTION,
    })
    return out


@router.delete("/records/{rid}")
def delete_record(
    rid: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_hr),
):
    attempt = db.query(MbtiAttempt).filter(MbtiAttempt.id == rid).first()
    if not attempt:
        raise HTTPException(404, "记录不存在")
    db.delete(attempt)
    db.commit()
    return {"success": True}
