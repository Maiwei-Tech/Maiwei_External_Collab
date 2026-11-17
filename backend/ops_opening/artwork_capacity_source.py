"""Physical work sets for currently active distribution artists. No performance multipliers."""
from collections import defaultdict
from datetime import datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, bindparam, func, text

from auth.models import User
from listing.additional_artwork_models import ArtworkAdditionalDelivery as Delivery, ArtworkAdditionalRequest as Extra
from listing.constants import business_line_filter_sql, is_puhuo_sku
from listing.db import get_db_engine
from listing.revised_work_models import ArtworkRevisedWork as Revision
from listing.services import artwork_dashboard as art
from listing.services.artwork_auto_assign import ph_artwork_designer_names
from listing.sets_review_models import ArtworkSetsReview as Review, COMPLETED_STATUSES
from ops_opening.source import ZONE, sku_key


_LIMIT = 10000


class CapacityRosterMismatch(ValueError):
    """The display name on an artwork task cannot identify one active employee."""


def _bounded(query):
    rows = query.limit(_LIMIT + 1).all()
    if len(rows) > _LIMIT:
        raise ValueError("美工产能事实超出读取范围")
    return rows


def _artist_names(db):
    names = ph_artwork_designer_names(db)
    if names:
        
        
        key = func.lower(func.trim(User.full_name))
        expected = {name.strip().lower() for name in names}
        counts = dict(db.query(key, func.count(User.id)).filter(User.is_active.is_(True),
                      key.in_(expected)).group_by(key).all())
        if len(expected) != len(names) or any(counts.get(k) != 1 for k in expected):
            raise CapacityRosterMismatch("在职美工姓名无法唯一对应员工账号，请核对通讯录")
    return names


def _business_read(conn, sql, names, **kwargs):
    query = text(sql + f" LIMIT {_LIMIT + 1}").bindparams(bindparam("names", expanding=True))
    rows = conn.execute(query, {"names": list(names), **kwargs}).mappings().all()
    if len(rows) > _LIMIT:
        raise ValueError("美工任务超出核对范围")
    return rows


def _queue(conn, names, clock):
    
    
    
    done = art._artwork_done_state_expr("t.sku")
    timeline = art._artwork_timeline_expr()
    line = business_line_filter_sql("t.sku", "puhuo")
    unknown = """(COALESCE(t.required_sets,m.artwork_required_sets) IS NULL OR
               (t.required_sets IS NULL AND JSON_UNQUOTE(JSON_EXTRACT(t.source_json,'$.artwork_estimate.pending'))='true'))"""
    single = _business_read(conn, f"""
        SELECT /*+ MAX_EXECUTION_TIME(5000) */ CASE WHEN {unknown} THEN NULL
            ELSE {art._artwork_outstanding_sets_sql()} END AS sets
        FROM listing_artwork_tasks t LEFT JOIN listing_product_master m ON m.sku=t.sku
        WHERE t.designer IN :names AND {line} AND COALESCE(t.artwork_required,m.artwork_required,1)=1
          AND COALESCE(t.task_status,m.artwork_status,'') NOT IN ('returned','已打回','unconfirmed','not_required','无需作图')
          AND (t.assigned_at IS NULL OR t.assigned_at<=:clock)
          AND {art._artwork_current_year_expr(timeline)} AND NOT {done}
          AND NOT {art._artwork_stale_not_required_expr(done,timeline)}
          AND NOT {art._folded_into_parent_expr('t.sku')} AND NOT {art._in_any_artwork_group_expr('t.sku')}""",
                            names, clock=clock)
    group_line = business_line_filter_sql("member.sku", "puhuo")
    other_line = business_line_filter_sql("member.sku", "jingpu")
    groups = _business_read(conn, f"""
        SELECT /*+ MAX_EXECUTION_TIME(5000) */ CASE WHEN g.required_sets IS NULL OR
          EXISTS (SELECT 1 FROM listing_artwork_group_members gm JOIN listing_artwork_tasks t ON t.sku=gm.sku
             LEFT JOIN listing_product_master m ON m.sku=gm.sku WHERE gm.group_id=g.id AND t.required_sets IS NULL
             AND ((g.required_sets=0 AND JSON_UNQUOTE(JSON_EXTRACT(t.source_json,'$.artwork_estimate.pending'))='true')
                 OR (t.task_status='revision_pending' AND (m.artwork_required_sets IS NULL
                     OR JSON_UNQUOTE(JSON_EXTRACT(t.source_json,'$.artwork_estimate.pending'))='true')))) THEN NULL
            ELSE {art._group_outstanding_sets_sql('g')} END AS sets
        FROM listing_artwork_groups g WHERE g.status='active' AND g.designer IN :names
          AND (g.assigned_at IS NULL OR g.assigned_at<=:clock)
          AND g.task_status NOT IN ('returned','已打回','unconfirmed','not_required','无需作图')
          AND EXISTS (SELECT 1 FROM listing_artwork_group_members member WHERE member.group_id=g.id AND {group_line})
          AND NOT EXISTS (SELECT 1 FROM listing_artwork_group_members member WHERE member.group_id=g.id AND {other_line})
          AND {art._group_not_done_expr('g')}""", names, clock=clock)
    return [r["sets"] for r in [*single, *groups]]


def _uploads(conn, names, start, end):
    
    
    return _business_read(conn, f"""
        SELECT /*+ MAX_EXECUTION_TIME(4000) */ e.sku,e.actor,DATE(e.occurred_at) AS day,
               EXISTS (SELECT 1 FROM listing_product_events previous_upload
                       WHERE previous_upload.sku=e.sku AND previous_upload.event_type='ARTWORK_UPLOAD'
                       AND previous_upload.occurred_at<DATE(e.occurred_at)) AS reupload,
               (SELECT MAX(g.id) FROM listing_artwork_group_members gm
                JOIN listing_artwork_groups g ON g.id=gm.group_id AND g.status='active' WHERE gm.sku=e.sku) AS gid
        FROM listing_product_events e WHERE e.event_type='ARTWORK_UPLOAD' AND e.actor IN :names
          AND e.occurred_at>=:start AND e.occurred_at<:end AND {business_line_filter_sql('e.sku','puhuo')}""",
                          names, start=start, end=end)


def _portal_sources(db, names, start, end):
    stamp = func.coalesce(Review.accounting_at, Review.created_at)
    reviews = _bounded(db.query(Review.sku, Review.designer_name, Review.group_id, Review.status, Review.accounting_at,
                       Review.created_at, Review.accounting_sets, Review.final_sets,
                       Review.workload_snapshot["businessLine"].as_string().label("line"),
                       Review.workload_snapshot["deliveryReady"].as_boolean().label("ready")).filter(
                       Review.designer_name.in_(names), stamp >= start, stamp < end))
    pending = _bounded(db.query(Extra.required_sets).filter(Extra.business_line == "puhuo", Extra.designer_name.in_(names),
                       Extra.status.in_(("assigned", "uploading", "rejected"))))
    deliveries = _bounded(db.query(Delivery.completed_at, Extra.status, Extra.final_sets, Extra.audit, Extra.approved_at).join(
                      Delivery, and_(Delivery.request_id == Extra.id, Delivery.id == Extra.current_delivery_id)).filter(
                      Extra.business_line == "puhuo", Extra.designer_name.in_(names), Extra.status.in_(("review", "done")),
                      Delivery.status == "ready", Delivery.completed_at >= start, Delivery.completed_at < end))
    revisions = _bounded(db.query(Revision.sku, Revision.designer_name, Revision.uploaded_at, Revision.sets,
                         Revision.submission_key, Review.status).outerjoin(Review, Review.id == Revision.review_id).filter(
                         Revision.business_line == "puhuo", Revision.designer_name.in_(names),
                         Revision.uploaded_at >= start, Revision.uploaded_at < end))
    return reviews, [r.required_sets for r in pending], deliveries, revisions


def _sum_known(values):
    return float(sum(v for v in values if v is not None))


def _daily(start, end, reviews, uploads, deliveries, revisions):
    regular, extra = defaultdict(list), defaultdict(list)
    performance_only = defaultdict(int)
    known, known_groups = set(), set()
    upload_keys = {(sku_key(r["sku"]), r["actor"], r["day"]) for r in uploads}
    for r in reviews:
        if (r.line or ("puhuo" if is_puhuo_sku(r.sku) else "jingpu")) != "puhuo":
            continue
        day = (r.accounting_at or r.created_at).date()
        key = (sku_key(r.sku), r.designer_name, day)
        known.add(key)
        if r.group_id:
            known_groups.add((r.group_id, r.designer_name, day))
        if r.status not in (*COMPLETED_STATUSES, "pending") or r.ready is False:
            continue
        if r.status == "pending" and r.ready is not True and key not in upload_keys:
            regular[day].append(None)
        else:
            increment = r.accounting_sets if r.accounting_at else None
            if increment is not None and r.status == "approved" and r.final_sets is not None:
                increment = r.final_sets
            regular[day].append(increment)
    for r in revisions:
        key = (sku_key(r.sku), r.designer_name, r.uploaded_at.date())
        known.add(key)
        if r.submission_key.startswith("legacy:") or r.status in (*COMPLETED_STATUSES, "pending"):
            extra[r.uploaded_at.date()].append(None if r.status == "pending" else r.sets)
    
    
    unmatched = {}
    for r in uploads:
        key = (sku_key(r["sku"]), r["actor"], r["day"])
        group_key = (r["gid"], r["actor"], r["day"])
        if key not in known and group_key not in known_groups:
            job = group_key if r["gid"] else key
            unmatched[job] = bool(r["reupload"]) and unmatched.get(job, True)
    for (_, _, day), reupload in unmatched.items():
        
        
        (extra if reupload else regular)[day].append(None)
    from listing.services.artwork_additional import final_sets_unit
    for r in deliveries:
        day = r.completed_at.date()
        approved = r.status == "done" and r.approved_at is not None
        physical = final_sets_unit(r) == "actual"
        extra[day].append(r.final_sets if approved and physical else None)
        performance_only[day] += int(approved and not physical)
    daily = []
    for i in range((end - start).days):
        day = start.date() + timedelta(days=i)
        core, other = regular[day], extra[day]
        daily.append({"date": day.isoformat(), "regular_sets": _sum_known(core), "regular_unknown_jobs": core.count(None),
                      "actual_sets": _sum_known(core + other), "unknown_jobs": core.count(None) + other.count(None),
                      "performance_only_jobs": performance_only[day]})
    return daily


def load_artwork_capacity(db, access, now):
    """Only yields team aggregates. The caller also verifies access to the full operational scope."""
    if not access.can_manage:
        raise HTTPException(403, "仅开品管理人员查看铺货美工产能")
    clock = now.astimezone(ZONE).replace(tzinfo=None) if now.tzinfo else now
    end = datetime.combine(clock.date() - timedelta(days=clock.weekday()), time.min)
    start = end - timedelta(days=28)
    try:
        names = _artist_names(db)
        reviews, additional_pending, deliveries, revisions = _portal_sources(db, names, start, end) if names else ([], [], [], [])
    finally:
        db.rollback()
    regular, uploads = [], []
    if names:
        with get_db_engine().connect() as conn:
            if conn.dialect.name == "mysql":
                conn.execute(text("SET TRANSACTION READ ONLY"))
            regular = _queue(conn, names, clock)
            uploads = _uploads(conn, names, start, end)
    backlog = regular + additional_pending
    return {"as_of": clock.date().isoformat(), "roster_count": len(names), "roster_basis": "current",
            "history_start": start.date().isoformat(), "history_end": (end.date() - timedelta(days=1)).isoformat(),
            "regular_backlog_jobs": len(regular), "regular_backlog_sets": _sum_known(regular),
            "regular_backlog_unknown": regular.count(None), "backlog_jobs": len(backlog),
            "backlog_sets": _sum_known(backlog), "backlog_unknown": backlog.count(None),
            "daily": _daily(start, end, reviews, uploads, deliveries, revisions)}
