"""Read-only homepage tasks for the signed-in employee, never a team scope."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
import json
import logging
import math
from zoneinfo import ZoneInfo

from sqlalchemy import or_, text

from auth.models import Department, User, user_departments
from ops_opening.access import OpeningAccess, roster
from ops_opening.models import OpeningActiveDay, OpeningPlan, OpeningPlanItem
from ops_opening import source


ZONE = ZoneInfo("Asia/Shanghai")
LIMIT = 5
MAX_ARTWORK_ROWS = 5000
ARTWORK_ROUTE = "/tools/ext/listing-artwork"
OPENING_ROUTE = "/ops-opening/index"
log = logging.getLogger(__name__)


def _now():
    return datetime.now(ZONE)


def _date_time(value):
    if value in (None, ""):
        return None
    result = datetime.fromisoformat(str(value)) if not isinstance(value, datetime) else value
    return result.replace(tzinfo=ZONE) if result.tzinfo is None else result.astimezone(ZONE)


def _iso(value):
    parsed = _date_time(value)
    return parsed.isoformat() if parsed else None


def _unavailable(kind):
    if kind == "artwork":
        return dict(status="unavailable", message="作图任务暂时无法读取，请稍后重试", route=ARTWORK_ROUTE,
                    total=None, today_assigned=None, pending=None, has_more=False, items=[])
    return dict(status="unavailable", message="开品任务暂时无法读取，请稍后重试", route=OPENING_ROUTE,
                target=None, target_status="unavailable", source_count=None, remaining=None,
                source_status="unavailable", has_more=False, items=[])


def _artwork_line(db, user_id):
    
    from listing.services.artwork_auto_assign import (
        ARTWORK_DEPT_NAME, PH_ARTWORK_DEPT_NAME, JP_ARTWORK_DEPT_NAME, _subtree_ids,
    )
    departments = db.query(Department.id, Department.name, Department.parent_id).all()
    tree = _subtree_ids(departments, [d.id for d in departments if d.name == ARTWORK_DEPT_NAME])
    memberships = {r[0] for r in db.query(user_departments.c.department_id).filter(
        user_departments.c.user_id == user_id).all()}
    for line, name in (("puhuo", PH_ARTWORK_DEPT_NAME), ("jingpu", JP_ARTWORK_DEPT_NAME)):
        ids = _subtree_ids(departments, [d.id for d in departments if d.id in tree and d.name == name])
        if memberships.intersection(ids):
            return line
    return None


def _unique_designer(db, user_id, name):
    
    
    matches = [(uid, str(full_name or "").strip().casefold())
               for uid, full_name in db.query(User.id, User.full_name).all()]
    return bool(name) and {uid for uid, value in matches if value == name.casefold()} == {user_id}


def _read_artwork_rows(engine, designer):
    """Use only SELECTs in an explicit read-only transaction; no legacy ensure_* calls."""
    from listing import queries as q
    done = q._artwork_done_full_expr("t.sku")
    columns = f"""t.sku, t.designer, t.assigned_at,
        COALESCE(t.task_status, m.artwork_status, '') AS task_status,
        COALESCE(t.artwork_required, m.artwork_required, 1) AS artwork_required,
        COALESCE(t.required_sets, m.artwork_required_sets) AS artwork_required_sets,
        COALESCE(t.completed_sets, m.image_completed_sets, 0) AS image_completed_sets,
        t.source_json AS artwork_source_json, t.image_uploaded_at,
        COALESCE(m.is_combo, 0) AS is_combo, m.product_name, m.main_image_url,
        CASE WHEN {done} THEN 1 ELSE 0 END AS artwork_done_state"""
    queries = (
        f"""SELECT {columns} FROM listing_artwork_tasks t
            LEFT JOIN listing_product_master m ON m.sku=t.sku
            WHERE t.designer=:designer AND NOT EXISTS (
                SELECT 1 FROM listing_artwork_group_members gm
                JOIN listing_artwork_groups g ON g.id=gm.group_id
                WHERE gm.sku=t.sku AND g.status='active')
            ORDER BY t.sku LIMIT :limit""",
        f"""SELECT {columns}, g.id AS group_id, g.designer AS group_designer,
                g.task_status AS group_status, g.required_sets AS group_required_sets,
                g.assigned_at AS group_assigned_at, gm.sku AS member_sku
            FROM listing_artwork_groups g
            JOIN listing_artwork_group_members gm ON gm.group_id=g.id
            LEFT JOIN listing_artwork_tasks t ON t.sku=gm.sku
            LEFT JOIN listing_product_master m ON m.sku=gm.sku
            WHERE g.designer=:designer AND g.status='active'
            ORDER BY g.id, gm.sort_order, gm.sku LIMIT :limit""",
    )
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = [[dict(row) for row in conn.execute(text(query), {
            "designer": designer, "limit": MAX_ARTWORK_ROWS + 1,
        }).mappings().all()] for query in queries]
        if any(len(part) > MAX_ARTWORK_ROWS for part in rows):
            raise ValueError("artwork task safety limit exceeded")
        conn.rollback()
    return rows


def _active_row(row):
    return row.get("artwork_required") == 1 and row.get("task_status") not in {
        "cancelled", "not_required", "无需作图", "returned", "已打回", "unconfirmed",
    }


def _estimate_pending(row):
    raw = row.get("artwork_source_json") or {}
    raw = json.loads(raw) if isinstance(raw, str) else raw
    return bool((raw.get("artwork_estimate") or {}).get("pending"))


def _estimate(row, value):
    if _estimate_pending(row):
        return None
    if value is None or isinstance(value, bool):
        return None
    result = float(value)
    return result if math.isfinite(result) and result > 0 else None


def _candidate(members, *, assigned_at, done, estimated_sets, group_id=None):
    first = members[0]
    revision = any(row.get("task_status") == "revision_pending" for row in members)
    return dict(sku=first["sku"], title=first.get("product_name") or first["sku"],
                image_url=source.safe_image(first.get("main_image_url")), assigned_at=_iso(assigned_at),
                state="revision_pending" if revision else "done" if done else "pending",
                estimated_sets=estimated_sets, group_id=group_id, member_count=len(members),
                _skus=[row["sku"] for row in members])


def _artwork_candidates(raw_rows, group_rows, designer, line):
    from listing import queries as q
    from listing.constants import biz_line_of
    from listing.services.artwork_groups import group_done_from_members
    candidates = []
    rows = [row for row in raw_rows if row.get("designer") == designer and _active_row(row)
            and biz_line_of(row.get("sku")) == line]
    
    for group in q._build_artwork_sku_single_groups(rows):
        first, members = group["primary"], group["members"]
        candidates.append(_candidate(members, assigned_at=group["assigned_at"], done=group["fam_done"],
                                     estimated_sets=_estimate(first, first.get("artwork_required_sets"))))
    grouped = defaultdict(list)
    for row in group_rows:
        grouped[row["group_id"]].append(row)
    claimed = set()
    for group_id, members in grouped.items():
        
        
        if any(row.get("designer") != designer or row.get("group_designer") != designer
               or not row.get("sku") or not _active_row(row)
               or biz_line_of(row["sku"]) != line for row in members):
            continue
        skus = {row["sku"] for row in members}
        if claimed.intersection(skus):
            raise ValueError("artwork member belongs to multiple active groups")
        claimed.update(skus)
        first = members[0]
        revision = any(row["task_status"] == "revision_pending" for row in members)
        done = group_done_from_members(
            {"task_status": first["group_status"], "isRevisionPending": revision}, skus,
            {row["sku"] for row in members if row["artwork_done_state"]})
        estimate = first.get("group_required_sets")
        
        estimate = None if any(_estimate_pending(row) for row in members) else _estimate(first, estimate)
        candidates.append(_candidate(members, assigned_at=first.get("group_assigned_at"), done=done,
                                     estimated_sets=estimate, group_id=group_id))
    return candidates


def _overlay_decisions(db, user_id, designer, candidates):
    from listing.sets_review_models import ArtworkSetsReview as Review
    skus = {sku for item in candidates for sku in item["_skus"]}
    group_ids = {item["group_id"] for item in candidates if item["group_id"] is not None}
    if not skus:
        return
    reviews = db.query(Review).filter(
        or_(Review.sku.in_(skus), Review.group_id.in_(group_ids)),
        or_(Review.designer_uid == user_id,
            (Review.designer_uid.is_(None) & (Review.designer_name == designer))),
        Review.status.in_(("pending", "rejected", "approved")),
    ).all()
    rank = {"approved": 0, "pending": 1, "rejected": 2}
    for item in candidates:
        
        if item["state"] != "done":
            continue
        matching = [review for review in reviews if
                    (review.group_id == item["group_id"] if item["group_id"] is not None else
                     review.group_id is None and review.sku in item["_skus"])
                    and (review.workload_snapshot or {}).get("deliveryReady") is not False]
        if matching:
            current = max(matching, key=lambda review: (rank[review.status], review.id))
            item["state"] = {"approved": "done", "pending": "review_pending",
                             "rejected": "rejected"}[current.status]


def _artwork_result(candidates, today, line):
    visible = []
    labels = {"done": "已完成", "pending": "待出图", "revision_pending": "待补图",
              "review_pending": "待主管审核", "rejected": "主管退回"}
    for candidate in candidates:
        item = dict(candidate)
        assigned = _date_time(item["assigned_at"])
        is_today = assigned is not None and assigned.date() == today
        if assigned is not None and assigned.date() > today:
            continue
        if not is_today and item["state"] == "done":
            continue
        item.update(is_today=is_today, state_label=labels[item["state"]], business_line=line,
                    route=ARTWORK_ROUTE)
        item.pop("_skus", None)
        visible.append(item)
    
    visible.sort(key=lambda item: (item["state"] == "done", item["assigned_at"] or "", item["sku"]))
    return dict(status="available", message="今天新分配及之前未完成的本人任务", route=ARTWORK_ROUTE,
                total=len(visible), today_assigned=sum(item["is_today"] for item in visible),
                pending=sum(item["state"] != "done" for item in visible),
                has_more=len(visible) > LIMIT, items=visible[:LIMIT])


def _artwork(db, user_id, designer, line, today):
    from listing.db import get_db_engine
    if not _unique_designer(db, user_id, designer):
        raise ValueError("artwork employee name is not unique")
    rows, groups = _read_artwork_rows(get_db_engine(), designer)
    candidates = _artwork_candidates(rows, groups, designer, line)
    _overlay_decisions(db, user_id, designer, candidates)
    return _artwork_result(candidates, today, line)


def _opening(db, user_id, today):
    
    item = db.query(OpeningPlanItem).join(
        OpeningActiveDay, OpeningActiveDay.item_id == OpeningPlanItem.id,
    ).join(OpeningPlan, OpeningPlan.id == OpeningPlanItem.plan_id).filter(
        OpeningActiveDay.employee_id == user_id, OpeningPlanItem.employee_id == user_id,
        OpeningActiveDay.work_date == today, OpeningPlanItem.work_date == today,
        OpeningActiveDay.plan_id == OpeningPlan.id, OpeningPlan.state == "published",
    ).one_or_none()
    target = item.target_count if item else None
    evidence = source.load_source_records(db, {user_id}, today - timedelta(days=today.weekday()))
    matched = user_id not in evidence["unmatched_employee_ids"]
    available = evidence["status"] != "unavailable" and matched
    products = [row for row in evidence["products"] if row["employee_id"] == user_id
                and row["work_date"] == today.isoformat()] if available else []
    products.sort(key=lambda row: (row["created_at"], row["sku"]), reverse=True)
    count = len(products) if available else None
    return dict(status="available", route=OPENING_ROUTE, target=target,
                target_status="assigned" if target is not None else "unassigned",
                source_count=count, remaining=max(0, target - count) if target is not None and count is not None else None,
                source_status=evidence["status"] if matched else "unmatched",
                message=evidence["message"] if matched else "领星开发人与本人尚未唯一匹配，记录数待核实",
                has_more=len(products) > LIMIT,
                items=[dict(sku=row["sku"], title=row["product_name"] or row["sku"],
                            image_url=source.safe_image(row["image_url"]), created_at=row["created_at"],
                            route=OPENING_ROUTE) for row in products[:LIMIT]])


def get_daily_tasks(db, user):
    """No caller-selected employee, designer, scope or date can widen this projection."""
    from portal.router import get_user_visible_menu_keys
    from listing.services.artwork_dashboard import ARTWORK_EXCLUDED_DESIGNERS
    today = _now().astimezone(ZONE).date()
    result = dict(date=today.isoformat(), timezone="Asia/Shanghai", roles=[], artwork=None, opening=None)
    if not user.is_active:
        return result
    user_id, name = user.id, (user.full_name or "").strip()
    menus = get_user_visible_menu_keys(user, db)
    if {"listing_artwork", "listing"}.intersection(menus):
        with db.begin_nested():
            line = _artwork_line(db, user_id)
        if line and name not in ARTWORK_EXCLUDED_DESIGNERS:
            result["roles"].append("artwork")
            try:
                with db.begin_nested():
                    result["artwork"] = _artwork(db, user_id, name, line, today)
            except Exception:
                log.warning("homepage artwork tasks unavailable", exc_info=False)
                result["artwork"] = _unavailable("artwork")
    if "ops_opening" in menus:
        
        access = OpeningAccess(user_id, name, False, False, {user_id})
        with db.begin_nested():
            people = roster(db, access, week_start=today - timedelta(days=today.weekday()))
        if any(person["id"] == user_id for person in people):
            result["roles"].append("opening")
            try:
                with db.begin_nested():
                    result["opening"] = _opening(db, user_id, today)
            except Exception:
                log.warning("homepage opening tasks unavailable", exc_info=False)
                result["opening"] = _unavailable("opening")
    return result
