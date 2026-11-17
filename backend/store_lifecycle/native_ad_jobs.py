"""Single claimed SB/SD day: no Portal connection is held during native HTTP."""
from datetime import date, timedelta
import re

from .advertising_sources import read_campaign_day
from .expense_models import now
from .expenses import utc
from .job_models import RefreshJob
from .models import StoreProfile
from .monitor_membership import is_monitored
from .operating_models import OperatingDaily
from .sources import save_daily_rows

AD_TYPES = {"sb_ads": "SB", "sd_ads": "SD"}
SOURCE_VERSION = "lingxing-campaign-v1"


class RefreshClaimLost(Exception):
    """The caller must roll back and must not overwrite another claim's state."""


def _identity(profile):
    return profile.sid, profile.currency, profile.marketplace_id, profile.seller_id


def _safe_error(exc):
    code = str(exc)
    return code if isinstance(exc, ValueError) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", code) else "AD_REPORT_UNAVAILABLE"


def execute_native_ad_refresh(db, job):
    """Return a result for the claim owner to commit with its final job state.

    Each call reads one day, even if the request spans 366 days. Network errors
    retain its committed checkpoint and stop rather than automatically retry.
    """
    if job.status != "RUNNING" or not job.started_at:
        raise RefreshClaimLost()
    if job.source not in AD_TYPES:
        raise ValueError("AD_TYPE_UNSUPPORTED")
    job_id, profile_id, source = job.id, job.profile_id, job.source
    started_at, first, last = utc(job.started_at), job.first, job.last
    previous = dict(job.result or {})
    day = date.fromisoformat(previous["next_from"]) if previous.get("next_from") else first
    if not first <= day <= last or (last - first).days >= 366:
        raise ValueError("AD_REPORT_DATE_INVALID")
    profile = db.get(StoreProfile, profile_id)
    if profile is None or not is_monitored(db, profile_id):
        return {**previous, "status": "CANCELED", "remaining": False, "reason": "店铺已移出监控或不存在"}
    identity = _identity(profile)
    
    db.commit()
    outcome, error = None, None
    try:
        outcome = read_campaign_day(AD_TYPES[source], identity[0], day, currency=identity[1])
    except Exception as exc:
        error = _safe_error(exc)
    finished = now()
    claimed = (db.query(RefreshJob).filter_by(id=job_id).populate_existing().with_for_update().one_or_none())
    if (claimed is None or claimed.status != "RUNNING" or utc(claimed.started_at) != started_at
            or (claimed.profile_id, claimed.source, claimed.first, claimed.last) != (profile_id, source, first, last)):
        raise RefreshClaimLost()
    profile = (db.query(StoreProfile).filter_by(id=profile_id).populate_existing().with_for_update().one_or_none())
    if profile is None or _identity(profile) != identity or not is_monitored(db, profile_id):
        return {**previous, "status": "CANCELED", "remaining": False, "reason": "店铺资料或监控状态已变更，未写入广告结果"}
    base = {**previous, "segment_from": day.isoformat(), "requested_from": first.isoformat(),
            "requested_to": last.isoformat()}
    if error:
        db.query(OperatingDaily).filter(OperatingDaily.profile_id == profile_id,
            OperatingDaily.domain == source, OperatingDaily.date == day,
            OperatingDaily.is_current.is_(True)).update(
                {OperatingDaily.quality: "ERROR", OperatingDaily.coverage_status: "UNKNOWN",
                 OperatingDaily.error_code: error}, synchronize_session=False)
        return {**base, "domains": {source: {"status": "ERROR", "error_code": error}},
                "next_from": day.isoformat(), "remaining": False,
                "completed_segments": list(previous.get("completed_segments", [])), "error_code": error}
    data = {"date": day, "domain": source, "source_version": SOURCE_VERSION,
        "metrics": outcome["metrics"], "currency": outcome["currency"], "quality": outcome["quality"],
        "coverage_status": outcome["coverage_status"], "source": outcome["source"],
        "scope": outcome["source_scope"], "source_as_of": None, "synced_at": finished,
        "date_basis": "SOURCE_BUSINESS_DATE", "timezone": None, "timezone_status": "UNVERIFIED",
        "attribution_window_days": outcome["attribution_window_days"],
        "maturity_status": "PROVISIONAL" if outcome["source_rows"] else "UNKNOWN",
        "error_code": outcome["error_code"]}
    save_daily_rows(db, profile_id, [data])
    empty = not outcome["source_rows"]
    completed = [*previous.get("completed_segments", []),
                 {"from": day.isoformat(), "to": day.isoformat(), "status": "PARTIAL" if empty else "SUCCEEDED"}]
    return {**base, "domains": {source: {"status": "MISSING" if empty else "OBSERVED",
                "days": 1, "error_code": outcome["error_code"]}},
            "next_from": (day + timedelta(days=1)).isoformat() if day < last else None,
            "remaining": day < last, "completed_segments": completed, "error_code": None}
