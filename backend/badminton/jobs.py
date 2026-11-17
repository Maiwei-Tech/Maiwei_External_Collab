"""Deadline catch-up on the dedicated scheduler, not a web/GET/startup side effect."""
import os
from types import SimpleNamespace

from badminton import timing

JOB_ID = "badminton_deadline_pairing"


def fill_after_deadline():
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler" or not timing.registration_expired():
        return
    from database import SessionLocal
    from badminton import brackets, pairing, service
    from badminton.models import Pairing, Tournament

    with SessionLocal() as db:
        service.require_schema(db)
        if db.get(Tournament, 1) is None or service.completion(db) or db.get(Pairing, 1) is not None or brackets.locked(db):
            return
        pairing.run(db, SimpleNamespace(id=0))
        db.commit()


def register_scheduled_job(*, startup=True, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler

    scheduler = get_scheduler()
    if scheduler is not None and scheduler.get_job(JOB_ID) is None:
        scheduler.add_job(fill_after_deadline, "interval", seconds=60, id=JOB_ID,
                          name="羽毛球截止后补配搭档", max_instances=1, coalesce=True,
                          misfire_grace_time=120)
