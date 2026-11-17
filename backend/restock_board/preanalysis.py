"""Serial preanalysis of ACL-checked pending weekly offers. Never changes decisions."""
import json
import logging
import os
import time
from datetime import date

from fastapi import HTTPException
from sqlalchemy.orm import Session

import database
from auth.models import User
from portal.menu_access import require_any_menu
from . import preanalysis_store as store
from .weekly_focus import week_start
from .weekly_focus_store import WeeklyFocusItem

log = logging.getLogger(__name__)
DAILY_LIMIT = 300


def pending_keys(db, user, search=None):
    from mwkj2_api.inventory_router import restock_suggestions_queue
    keys = set()
    for page in range(1, 101):
        
        
        data = restock_suggestions_queue(
            current_user=user, db=db, search=search,
            shop="all", operator="all", team="all", grade="all",
            state="pending", diagnosis_action="all", tag=None,
            page=page, size=100, compact=True,
            include_state_pages=False, include_weekly_execution=False,
        )
        items = data.get("items", [])
        keys.update((str(item.get("sid") or ""), str(item.get("asin") or ""),
                     str(item.get("sku") or "")) for item in items)
        if len(items) < 100:
            return keys
    raise RuntimeError("pending_queue_truncated")


def authorized_targets(db, today, *, this_week=False):
    """Intersect persisted exact child offers with each owner's current pending queue."""
    query = db.query(WeeklyFocusItem).filter(
        WeeklyFocusItem.selected_on <= today, WeeklyFocusItem.due_on >= today,
        WeeklyFocusItem.completed_on.is_(None))
    if this_week:
        query = query.filter(WeeklyFocusItem.week_start == week_start(today))
    by_owner = {}
    for row in query.all():
        target = (row.evidence or {}).get("priority", {}).get("offer", {})
        key = (str(target.get("sid") or ""), str(target.get("asin") or ""),
               str(target.get("sellerSku") or ""))
        if all(key) and key[0] == str(row.sid):
            by_owner.setdefault(row.owner_user_id, set()).add(key)
    result, skipped, seen = [], [], set()
    gate = require_any_menu("amz_restock_workbench", "amz")
    for uid, keys in sorted(by_owner.items()):
        try:
            user = db.get(User, uid)
            if user is None or not user.is_active:
                skipped.append({"owner": uid, "reason": "inactive"})
                continue
            gate(current_user=user, db=db)
            pending = pending_keys(db, user)
            for key in sorted(keys & pending):
                if key not in seen:
                    result.append({"owner": uid, "key": key})
                    seen.add(key)
        except HTTPException as exc:
            db.rollback()
            skipped.append({
                "owner": uid,
                "reason": "HTTPException",
                "statusCode": exc.status_code,
                "detail": str(exc.detail),
            })
        except Exception as exc:
            db.rollback()
            skipped.append({"owner": uid, "reason": type(exc).__name__})
        print(json.dumps({"event": "scope_checked", "owner": uid,
                          "targets": len(result)}, ensure_ascii=False), flush=True)
    return result, skipped


def analyze_one(target, today):
    from .router import detail_listing_info
    from ops_ai.router import _check_scope
    from ops_ai import service as ai
    from .copy_translation import translate_review_bundle
    key = tuple(target["key"])
    with Session(database.engine) as db:
        user = db.get(User, target["owner"])
        if user is None or not user.is_active:
            return {"status": "skipped", "reason": "inactive"}
        require_any_menu("amz_restock_workbench", "amz")(current_user=user, db=db)
        _check_scope(user, db, key[0])
        if key not in pending_keys(db, user, search=key[1]):
            return {"status": "skipped", "reason": "no_longer_pending"}
        if not store.claim(db, key, today):
            return {"status": "reused", "reason": "already_attempted_today"}
        name = user.full_name or user.username
    result = {"status": "partial", "reviews": "not_checked", "diagnosis": "not_started"}
    try:
        reviews = store.read_reviews(*key)
        if reviews is None:
            try:
                with Session(database.engine) as db:
                    user = db.get(User, target["owner"])
                    payload = detail_listing_info(key[1], sid=key[0], seller_sku=key[2],
                        local_sku="", current_user=user, db=db, verify_live=False,
                        translate_cn=True, refresh_reviews=True)
                reviews = {"reviewInsights": payload["reviewInsights"],
                           "publicReviews": payload["publicReviews"]}
            except Exception as exc:
                result["reviewError"] = type(exc).__name__
        elif any(r.get("translationCn", {}).get("status") != "translated"
                 for r in reviews["publicReviews"].get("reviews", [])):
            missing = [r for r in reviews["publicReviews"].get("reviews", [])
                       if r.get("translationCn", {}).get("status") != "translated"]
            translations = translate_review_bundle(missing)
            for row in missing:
                row["translationCn"] = translations.get(str(row.get("id") or ""), {})
            store.save_reviews(*key, reviews, fetched=False)
        if reviews:
            public = reviews["publicReviews"]
            result["reviews"] = public.get("status")
            result["reviewCount"] = len(public.get("reviews", []))
            result["translatedCount"] = sum(r.get("translationCn", {}).get("status") == "translated"
                                             for r in public.get("reviews", []))
            result["insights"] = reviews["reviewInsights"].get("status")
        
        with Session(database.engine) as db:
            user = db.get(User, target["owner"])
            if user is None or not user.is_active:
                raise RuntimeError("owner_inactive")
            require_any_menu("amz_restock_workbench", "amz")(current_user=user, db=db)
            _check_scope(user, db, key[0])
        response = ai.start_diagnosis(*key, created_by=f"自动预分析/{name}", refresh=False)
        deadline = time.monotonic() + 720
        while response.get("status") == "running" and time.monotonic() < deadline:
            time.sleep(3)
            response = ai.diagnosis_status(*key)
        result["diagnosis"] = response.get("status", "unknown")
        if result["diagnosis"] == "done" and result["reviews"] in {"available", "no_data"}:
            if result.get("translatedCount", 0) == result.get("reviewCount", 0):
                result["status"] = "done"
    except Exception as exc:
        result["errorType"] = type(exc).__name__
    finally:
        with Session(database.engine) as db:
            store.finish(db, key, today, result)
    return result


def run_batch(*, execute_date=None, this_week=False, limit=DAILY_LIMIT):
    today = date.today()
    if not 1 <= limit <= DAILY_LIMIT:
        raise ValueError("limit must be between 1 and 300")
    if execute_date is not None and execute_date != today:
        raise ValueError("execute_date must be today")
    with Session(database.engine) as db:
        targets, skipped = authorized_targets(db, today, this_week=this_week)
    report = {"date": today.isoformat(), "targetCount": len(targets), "skippedOwners": skipped, "items": []}
    print(json.dumps({"event": "preview", **report}, ensure_ascii=False), flush=True)
    if execute_date is None:
        return report
    for target in targets[:min(limit, DAILY_LIMIT)]:
        if date.today() != today:
            report["stopped"] = "date_changed"
            break
        try:
            result = analyze_one(target, today)
        except Exception as exc:
            result = {"status": "error", "errorType": type(exc).__name__}
        item = {**target, **result}
        report["items"].append(item)
        print(json.dumps({"event": "item", **item}, ensure_ascii=False), flush=True)
        
        time.sleep(2)
    report["deferredCount"] = len(targets) - len(report["items"])
    report["processed"] = len(report["items"])
    report["done"] = sum(item["status"] == "done" for item in report["items"])
    report["failed"] = sum(item["status"] in {"partial", "error"} for item in report["items"])
    print(json.dumps({"event": "finished", **report}, ensure_ascii=False), flush=True)
    return report


def run_daily():
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "scheduler_role_required"}
    result = run_batch(execute_date=date.today())
    if result["failed"] or result["skippedOwners"]:
        raise RuntimeError(f"Preanalysis incomplete: done={result['done']}, "
                           f"failed={result['failed']}, skippedOwners={len(result['skippedOwners'])}; "
                           "per-offer results retained in ops_product_preanalysis")
    return result


def register_scheduled_job(*, startup=False, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import get_job_definition, JOB_ID_OPS_PREANALYSIS
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler:
        register_managed_job(scheduler, get_job_definition(JOB_ID_OPS_PREANALYSIS),
                             run_daily, startup=False, quiet=quiet)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute-date", type=date.fromisoformat)
    parser.add_argument("--this-week", action="store_true")
    parser.add_argument("--limit", type=int, default=DAILY_LIMIT)
    args = parser.parse_args()
    os.environ["PORTAL_PROCESS_ROLE"] = "web"
    os.environ["PROMPT_GEN_WORKER_DISABLED"] = "1"
    os.environ["FBA_INBOUND_WRITE_DISABLED"] = "1"
    from db_url import build_main_db_url
    database.init_db(build_main_db_url(charset=False))
    run_batch(execute_date=args.execute_date, this_week=args.this_week, limit=args.limit)
