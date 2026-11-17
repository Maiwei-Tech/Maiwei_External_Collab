from datetime import date
from typing import Literal
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session
from auth.dependencies import get_current_active_user
from database import get_db
from .acl import get_profile, has_capability, require_capability
from . import coverage

router = APIRouter()


class CoverageInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, populate_by_name=True)
    domain: Literal['sales', 'sp_ads', 'sb_ads', 'sd_ads']
    first: date = Field(alias='from')
    last: date = Field(alias='to')
    fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')
    timezone: str = Field(min_length=1, max_length=80)
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    zero_dates: list[date] = Field(default_factory=list, max_length=90)
    attribution_window_days: int | None = Field(default=None, ge=1, le=90)
    maturity_status: Literal['PROVISIONAL', 'FINAL'] = 'PROVISIONAL'
    batch_reference: str = Field(min_length=3, max_length=500)
    reason: str = Field(min_length=5, max_length=1000)
    evidence: list[str] = Field(min_length=1, max_length=5)
    confirmed: StrictBool


@router.get('/shops/{shop_id}/coverage')
def inspect_coverage(shop_id: str, domain: Literal['sales', 'sp_ads', 'sb_ads', 'sd_ads'],
                     first: date = Query(alias='from'), last: date = Query(alias='to'),
                     user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    profile = get_profile(db, user, shop_id)
    if domain in coverage.AD_DOMAINS:
        require_capability(user, 'ads')
    result = coverage.preview(db, profile, domain, first, last)
    result['can_verify'] = has_capability(user, 'manage')
    return result


@router.post('/shops/{shop_id}/coverage/verify', status_code=201)
def verify_coverage(shop_id: str, body: CoverageInput, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    profile = get_profile(db, user, shop_id, lock=True)
    require_capability(user, 'manage')
    if body.domain in coverage.AD_DOMAINS:
        require_capability(user, 'ads')
    row = coverage.verify(db, user, profile, body)
    db.commit()
    return coverage.review_dto(row)
