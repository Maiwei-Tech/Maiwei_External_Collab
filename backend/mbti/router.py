"""MBTI 测评作答链路(公开入口 + 全部凭 `X-Mbti-Token` 的作答/交卷/看结果端点)。

**员工与候选人共用这一条链路**:两个 start 入口(本文件的公开 `/start` 与
[`employee_router`](employee_router.py) 的 `/my/start`)都产出同一种 attempt + token,
之后 answer / submit / result 完全相同。作答页因此没有任何鉴权分支。

无计时、无反作弊(与 disc 同):这是自我认知工具,不是考试。
"""
from datetime import datetime
from typing import Optional
from secrets import token_urlsafe

from fastapi import APIRouter, Depends, HTTPException, Header, Request
from sqlalchemy.orm import Session

from database import get_db
from mbti import instrument, scoring
from mbti.models import MbtiAttempt, MbtiAnswer
from mbti.schemas import (
    MbtiStartRequest, MbtiStartResponse, MbtiAnswerPayload, MbtiResultResponse,
)

router = APIRouter(prefix="/api/mbti", tags=["MBTI 测评"])




def create_attempt(
    db: Session,
    request: Request,
    *,
    name: str,
    phone: Optional[str],
    user_id: Optional[int],
) -> tuple[MbtiAttempt, str]:
    """See the collaboration README for environment and data scope."""
    token = token_urlsafe(32)
    attempt = MbtiAttempt(
        user_id=user_id,
        candidate_name=name,
        candidate_phone=phone,
        token=token,
        started_at=datetime.now(),
        ip=request.client.host if request.client else None,
        user_agent=(request.headers.get("user-agent") or "")[:255],
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    return attempt, token


def start_response(attempt: MbtiAttempt, token: str) -> MbtiStartResponse:
    return MbtiStartResponse(
        attempt_id=attempt.id,
        token=token,
        items=instrument.items_for_candidate(),
        saved_answers=saved_answers(attempt),
        status=attempt.status,
    )


def saved_answers(attempt: MbtiAttempt) -> dict[int, int]:
    return {a.item_no: a.value for a in attempt.answers}


def result_payload(attempt: MbtiAttempt) -> MbtiResultResponse:
    """交卷后从库里存的 raw 复算展示值;未交卷则按当前草稿实时算(类型码留空)。

    百分比 / 类型码都是 raw 的纯函数,只存 raw、展示时复算 —— 存两份迟早对不上。
    """
    if attempt.status == "submitted" and attempt.score_ie is not None:
        raw = {
            "IE": attempt.score_ie,
            "SN": attempt.score_sn,
            "FT": attempt.score_ft,
            "JP": attempt.score_jp,
        }
        derived = scoring.derive(raw)
        type_code = attempt.type_code
    else:
        raw = scoring.raw_scores(saved_answers(attempt))
        derived = scoring.derive(raw)
        type_code = None      

    return MbtiResultResponse(
        attempt_id=attempt.id,
        candidate_name=attempt.candidate_name,
        submitted_at=attempt.submitted_at,
        duration_seconds=attempt.duration_seconds,
        raw=raw,
        letters=derived["letters"],
        type_code=type_code,
        percentages=derived["percentages"],
        borderline=derived["borderline"],
        status=attempt.status,
    )


def load_attempt(db: Session, attempt_id: int, token: Optional[str]) -> MbtiAttempt:
    attempt = db.query(MbtiAttempt).filter(MbtiAttempt.id == attempt_id).first()
    if not attempt:
        raise HTTPException(404, "测评记录不存在")
    if not token:
        raise HTTPException(401, "缺少 X-Mbti-Token")
    if attempt.token != token:
        raise HTTPException(403, "Token 不匹配")
    return attempt


def finalize(db: Session, attempt: MbtiAttempt) -> MbtiResultResponse:
    """计分并落库。要求 32 题全答 —— 缺答按中性折算会静默把人往临界推。"""
    answers = saved_answers(attempt)
    result = scoring.compute(answers)
    if result["answered"] < instrument.ITEM_COUNT:
        raise HTTPException(
            400,
            f"还有 {instrument.ITEM_COUNT - result['answered']} 题没答,答完才能提交",
        )

    raw = result["raw"]
    attempt.score_ie = raw["IE"]
    attempt.score_sn = raw["SN"]
    attempt.score_ft = raw["FT"]
    attempt.score_jp = raw["JP"]
    attempt.type_code = result["type_code"]
    attempt.submitted_at = datetime.now()
    if attempt.started_at:
        attempt.duration_seconds = int(
            (attempt.submitted_at - attempt.started_at).total_seconds()
        )
    attempt.status = "submitted"
    db.commit()
    db.refresh(attempt)
    return result_payload(attempt)




@router.get("/config")
def public_config():
    return {
        "total_items": instrument.ITEM_COUNT,
        "min_value": instrument.MIN_VALUE,
        "max_value": instrument.MAX_VALUE,
        "attribution": instrument.ATTRIBUTION,
    }




@router.post("/start", response_model=MbtiStartResponse)
def start_test(
    payload: MbtiStartRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    name = (payload.name or "").strip()
    phone = (payload.phone or "").strip().replace(" ", "").replace("-", "")
    if not name or not phone:
        raise HTTPException(400, "姓名和手机号必填")

    attempt, token = create_attempt(
        db, request, name=name[:50], phone=phone[:20], user_id=None
    )
    return start_response(attempt, token)




@router.get("/{attempt_id}", response_model=MbtiStartResponse)
def get_attempt(
    attempt_id: int,
    x_mbti_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = load_attempt(db, attempt_id, x_mbti_token)
    return start_response(attempt, attempt.token)




@router.post("/{attempt_id}/answer")
def save_answer(
    attempt_id: int,
    payload: MbtiAnswerPayload,
    x_mbti_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = load_attempt(db, attempt_id, x_mbti_token)
    if attempt.status != "in_progress":
        raise HTTPException(400, "已交卷,无法修改")

    item_no = int(payload.item_no)
    if item_no not in instrument.ITEMS_BY_NO:
        raise HTTPException(400, "题号超出范围")
    value = int(payload.value)
    if value < instrument.MIN_VALUE or value > instrument.MAX_VALUE:
        raise HTTPException(400, "分值超出范围")

    answer = db.query(MbtiAnswer).filter(
        MbtiAnswer.attempt_id == attempt_id,
        MbtiAnswer.item_no == item_no,
    ).first()
    if not answer:
        db.add(MbtiAnswer(attempt_id=attempt_id, item_no=item_no, value=value))
    else:
        answer.value = value
    db.commit()
    return {"success": True}




@router.post("/{attempt_id}/submit", response_model=MbtiResultResponse)
def submit_test(
    attempt_id: int,
    x_mbti_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = load_attempt(db, attempt_id, x_mbti_token)
    if attempt.status != "in_progress":
        return result_payload(attempt)     
    return finalize(db, attempt)




@router.get("/{attempt_id}/result", response_model=MbtiResultResponse)
def get_result(
    attempt_id: int,
    x_mbti_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    attempt = load_attempt(db, attempt_id, x_mbti_token)
    return result_payload(attempt)
