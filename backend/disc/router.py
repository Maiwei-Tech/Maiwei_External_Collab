"""DISC 测评候选人侧公开端点(无需登录,凭 attempt token 鉴权)。

镜像 exam/router.py 的续答机制,但**无计时、无反作弊**;答题为每组选一个「最像
(Most)」+ 一个「最不像(Least)」(强制选择),逐组保存草稿、可断线续答,交卷后
按 Most/Least 累加计分出 D/I/S/C 画像(见 scoring.py)。
"""
from datetime import datetime
from typing import Optional
from secrets import token_urlsafe
from fastapi import APIRouter, Depends, HTTPException, Header, Request
from sqlalchemy.orm import Session

from database import get_db
from disc.models import DiscAttempt, DiscAnswer
from disc.schemas import (
    DiscStartRequest, DiscStartResponse, DiscAnswerPayload, DiscResultResponse,
)
from disc import instrument, scoring

router = APIRouter(prefix="/api/disc", tags=["DISC 测评"])




def _verify_token(attempt: DiscAttempt, token: Optional[str]) -> None:
    if not token:
        raise HTTPException(401, "缺少 X-Disc-Token")
    if attempt.token != token:
        raise HTTPException(403, "Token 不匹配")


def _saved_answers(attempt: DiscAttempt) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for a in attempt.answers:
        
        v = a.values if isinstance(a.values, dict) else {}
        out[a.group_no] = {"most": v.get("most"), "least": v.get("least")}
    return out




@router.get("/config")
def public_config():
    return {
        "total_groups": instrument.GROUP_COUNT,
        "total_items": instrument.GROUP_COUNT * 4,
    }




@router.post("/start", response_model=DiscStartResponse)
def start_test(
    payload: DiscStartRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    name = (payload.name or "").strip()
    phone = (payload.phone or "").strip().replace(" ", "").replace("-", "")
    if not name or not phone:
        raise HTTPException(400, "姓名和手机号必填")

    token = token_urlsafe(32)
    attempt = DiscAttempt(
        candidate_name=name,
        candidate_phone=phone,
        token=token,
        ip=request.client.host if request.client else None,
        user_agent=(request.headers.get("user-agent") or "")[:255],
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)

    return DiscStartResponse(
        attempt_id=attempt.id,
        token=token,
        groups=instrument.groups_for_candidate(),
        saved_answers={},
        status=attempt.status,
    )




@router.get("/{attempt_id}", response_model=DiscStartResponse)
def get_attempt(
    attempt_id: int,
    x_disc_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """断线续答:返回题目 + 已答滑块值 + 状态。"""
    attempt = db.query(DiscAttempt).filter(DiscAttempt.id == attempt_id).first()
    if not attempt:
        raise HTTPException(404, "测评记录不存在")
    _verify_token(attempt, x_disc_token)

    return DiscStartResponse(
        attempt_id=attempt.id,
        token=attempt.token,
        groups=instrument.groups_for_candidate(),
        saved_answers=_saved_answers(attempt),
        status=attempt.status,
    )




@router.post("/{attempt_id}/answer")
def save_answer(
    attempt_id: int,
    payload: DiscAnswerPayload,
    x_disc_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = db.query(DiscAttempt).filter(DiscAttempt.id == attempt_id).first()
    if not attempt:
        raise HTTPException(404, "测评记录不存在")
    _verify_token(attempt, x_disc_token)
    if attempt.status != "in_progress":
        raise HTTPException(400, "已交卷,无法修改")

    gno = int(payload.group_no)
    if gno < 1 or gno > instrument.GROUP_COUNT:
        raise HTTPException(400, "题组号超出范围")

    def _norm(v):
        """校验组内位置:None 透传(未选完),否则须为 0..3。"""
        if v is None:
            return None
        iv = int(v)
        if iv < 0 or iv > 3:
            raise HTTPException(400, "选项位置超出范围")
        return iv

    most = _norm(payload.most)
    least = _norm(payload.least)
    if most is not None and least is not None and most == least:
        raise HTTPException(400, "「最像」与「最不像」不能是同一个词")

    pick = {"most": most, "least": least}
    answer = db.query(DiscAnswer).filter(
        DiscAnswer.attempt_id == attempt_id,
        DiscAnswer.group_no == gno,
    ).first()
    if not answer:
        answer = DiscAnswer(attempt_id=attempt_id, group_no=gno, values=pick)
        db.add(answer)
    else:
        answer.values = pick
    db.commit()
    return {"success": True}




@router.post("/{attempt_id}/submit", response_model=DiscResultResponse)
def submit_test(
    attempt_id: int,
    x_disc_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = db.query(DiscAttempt).filter(DiscAttempt.id == attempt_id).first()
    if not attempt:
        raise HTTPException(404, "测评记录不存在")
    _verify_token(attempt, x_disc_token)

    if attempt.status != "in_progress":
        return _result_payload(attempt)

    result = scoring.compute(_saved_answers(attempt))
    s = result["scores"]
    attempt.score_d = s["D"]
    attempt.score_i = s["I"]
    attempt.score_s = s["S"]
    attempt.score_c = s["C"]
    attempt.primary_type = result["primary"]
    attempt.secondary_type = result["secondary"]
    attempt.submitted_at = datetime.now()
    if attempt.started_at:
        attempt.duration_seconds = int((attempt.submitted_at - attempt.started_at).total_seconds())
    attempt.status = "submitted"
    db.commit()
    db.refresh(attempt)
    return _result_payload(attempt)




@router.get("/{attempt_id}/result", response_model=DiscResultResponse)
def get_result(
    attempt_id: int,
    x_disc_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = db.query(DiscAttempt).filter(DiscAttempt.id == attempt_id).first()
    if not attempt:
        raise HTTPException(404, "测评记录不存在")
    _verify_token(attempt, x_disc_token)
    return _result_payload(attempt)


def _result_payload(attempt: DiscAttempt) -> DiscResultResponse:
    return DiscResultResponse(
        attempt_id=attempt.id,
        candidate_name=attempt.candidate_name,
        submitted_at=attempt.submitted_at,
        duration_seconds=attempt.duration_seconds,
        scores={
            "D": attempt.score_d or 0,
            "I": attempt.score_i or 0,
            "S": attempt.score_s or 0,
            "C": attempt.score_c or 0,
        },
        primary=attempt.primary_type,
        secondary=attempt.secondary_type,
        status=attempt.status,
    )
