"""Durable enqueue and scoped reads; HTTP requests never consume jobs."""
import hashlib
import uuid
from datetime import UTC, date, timedelta
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from .analysis_rules import _PROMPT
from .errors import LostLease
from .models import ReturnsDelivery, ReturnsJob
from .periods import ReturnsJobRequest

RULES_VERSION = "2026-10-09-v1"

def db_now(db):
    value = db.scalar(select(func.current_timestamp()))
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value

def enqueue(db, shop, month, model, user_id=None):
    params = ReturnsJobRequest(shop=shop, month=month).resolve()
    if params["through"]:
        raise ValueError("只支持已结束的完整月份")
    existing = db.query(ReturnsJob).filter_by(shop=shop, month=month).first()
    if existing:
        return existing
    params.update(model=model, prompt=_PROMPT, rules_version=RULES_VERSION,
                  prompt_sha256=hashlib.sha256(_PROMPT.encode()).hexdigest())
    now = db_now(db)
    job = ReturnsJob(id=uuid.uuid4().hex, shop=shop, month=month, params=params, created_by=user_id,
                     next_run_at=now, created_at=now, updated_at=now)
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
        db.commit()
    except IntegrityError:
        db.rollback()
        job = db.query(ReturnsJob).filter_by(shop=shop, month=month).one()
    return job

def claim(db):
    now = db_now(db)
    eligible = or_(and_(ReturnsJob.status.in_(["queued", "waiting"]), ReturnsJob.next_run_at <= now),
                   and_(ReturnsJob.status == "running", ReturnsJob.lease_until < now))
    candidate = db.query(ReturnsJob.id).filter(eligible).order_by(ReturnsJob.next_run_at, ReturnsJob.created_at).first()
    if not candidate:
        db.rollback()
        return None
    token = uuid.uuid4().hex
    count = db.execute(update(ReturnsJob).where(ReturnsJob.id == candidate[0], eligible).values(
        status="running", lease_token=token, lease_until=now + timedelta(minutes=10), updated_at=now)).rowcount  # gitleaks:allow -- token variable, not a credential
    db.commit()
    if not count:
        return None
    return db.get(ReturnsJob, candidate[0])

def save_owned(db, job, token):
    with db.no_autoflush:
        owner = db.execute(select(ReturnsJob.lease_token, ReturnsJob.lease_until).where(
            ReturnsJob.id == job.id).with_for_update()).first()
        now = db_now(db)
        if not owner or owner[0] != token or not owner[1] or owner[1] <= now:
            db.rollback()
            raise LostLease("执行所有权已失效")
        job.updated_at = now
        job.lease_until = now + timedelta(minutes=10)
        db.flush()
        db.commit()

def finish_step(db, job, token, *, delay=0):
    job.status = "waiting" if delay else "queued"
    job.next_run_at = db_now(db) + timedelta(seconds=delay)
    job.failures = 0
    job.failure_since = None
    job.error_code = None
    save_owned(db, job, token)

def serialize(job):
    return {"id": job.id, "shop": job.shop, "month": job.month, "status": job.status,
            "stage": job.stage, "message": job.message, "data_complete": job.data_complete,
            "summary": job.summary, "error_code": job.error_code,
            "next_run_at": job.next_run_at.isoformat()+"Z" if job.next_run_at else None,
            "updated_at": job.updated_at.isoformat()+"Z", "created_at": job.created_at.isoformat()+"Z"}

def visible_names(user, db):
    from auth.utils import is_admin
    from stores.acl import get_user_visible_stores
    if is_admin(user):
        return None
    
    return {store.name.strip() for store in get_user_visible_stores(user, db)}

def scoped_jobs(user, db):
    names = visible_names(user, db)
    query = db.query(ReturnsJob)
    return query if names is None else query.filter(ReturnsJob.shop.in_(names))

def previous_delivery(db, job, *, exclude_id=None):
    first = job.month + "-01"
    end = date.fromisoformat(job.params["end_exclusive"][:10]) - timedelta(days=1)
    overlap = db.query(ReturnsDelivery).filter(ReturnsDelivery.shop == job.shop,
        ReturnsDelivery.start <= end.isoformat(), ReturnsDelivery.end >= first,
        ReturnsDelivery.status.in_(["sending", "sent", "unknown", "blocked"]))
    if exclude_id is not None:
        overlap = overlap.filter(ReturnsDelivery.id != exclude_id)
    return overlap.first()
