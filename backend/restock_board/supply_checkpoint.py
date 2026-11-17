"""Persist completed store IDs together with their task changes, never payloads.

Collection must finish first. Resume only an identical normalized input and
store set; a changed source or explicit manual rerun starts a new pass.
"""
from collections import Counter
import hashlib
import json

from .supply_tracking_models import RestockTrackRun, RestockTrackTask

VERSION = 1


def fingerprint(data):
    
    
    value = {**data, "sources": [[list(key), source] for key, source in sorted(data["sources"].items())]}
    digest = hashlib.sha256()
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, default=lambda v: v.isoformat())
    for part in encoder.iterencode(value):
        digest.update(part.encode("utf-8"))
    return digest.hexdigest()


def apply_stores(db, conn, data, *, run_id, day, now, force, check_budget, check_lock):
    from . import supply_jobs as jobs

    
    
    tasks = db.query(RestockTrackTask).filter(RestockTrackTask.closed_at.is_(None)).all()
    sids = sorted({src["sid"] for src in data["sources"].values()} | {t.sid for t in tasks})
    source_hash = fingerprint(data)
    done, counts, closed = [], Counter(), Counter()
    previous = (db.query(RestockTrackRun).filter(RestockTrackRun.run_date == day,
                RestockTrackRun.id < run_id, RestockTrackRun.summary.is_not(None))
                .order_by(RestockTrackRun.id.desc()).first())
    checkpoint = (previous.summary or {}).get("_checkpoint", {}) if previous else {}
    if (not force and previous and previous.status in ("failed", "running")
            and checkpoint.get("version") == VERSION and checkpoint.get("fingerprint") == source_hash
            and set(sids) <= set(checkpoint.get("sids", []))):
        
        
        sids = list(checkpoint["sids"])
        done = list(checkpoint["done"])
        if len(done) != len(set(done)) or not set(done) <= set(sids):
            raise RuntimeError("Invalid supply tracking checkpoint")
        counts.update(checkpoint["counts"])
        closed.update(checkpoint["closed"])

    def save_progress():
        run = db.get(RestockTrackRun, run_id)
        run.summary = {"_checkpoint": {"version": VERSION, "fingerprint": source_hash,
            "sids": sids, "done": list(done), "counts": dict(counts), "closed": dict(closed)},
            "completedStores": len(done), "totalStores": len(sids)}
        check_budget()
        check_lock()
        db.commit()

    
    
    is_workday = jobs._workday_fn(db, day)
    owner_ids = jobs._owner_ids(db, data["sources"], tasks)
    
    save_progress()
    for sid in sids:
        if sid in done:
            continue
        result = jobs.apply(db, conn, data, day=day, now=now, is_workday=is_workday,
                            owner_ids=owner_ids, sid=sid, write_stats=False)
        counts.update({key: result[key] for key in ("opened", "reopened")})
        closed.update(result["closed"])
        done.append(sid)
        
        
        save_progress()
    tasks = db.query(RestockTrackTask).filter(RestockTrackTask.closed_at.is_(None)).all()
    return jobs.summarize(db, data, day, tasks, counts, closed)
