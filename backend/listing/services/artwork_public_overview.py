"""Shared, read-only SKU progress. Deliberately separate from set-based settlement."""
from datetime import date, datetime, timedelta
import json

from sqlalchemy import text

from listing import queries as q
from listing.constants import LISTING_ARTWORK_TASKS_TABLE, LISTING_PRODUCT_MASTER_TABLE, PRODUCTS_TABLE
from listing.services import artwork_dashboard as ad


def period_bounds(period, anchor):
    if period not in {"week", "month"}:
        raise ValueError("统计维度只能为 week 或 month")
    if not isinstance(anchor, date):
        anchor = date.fromisoformat(anchor)
    if period == "week":
        start = anchor - timedelta(days=anchor.weekday())
        return start, start + timedelta(days=7)
    start = anchor.replace(day=1)
    return start, (start.replace(day=28) + timedelta(days=4)).replace(day=1)


def overview_sql():
    
    done = q._artwork_done_full_expr("t.sku")
    done_at = q._artwork_done_at_display_expr("t.sku")
    child = ad._assignment_child_covered_expr('t.sku')
    return text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(10000) */ * FROM (
        SELECT
            {child} AS assignment_child,
            t.sku, COALESCE(m.product_name, '') AS product_name,
            COALESCE(NULLIF(TRIM(t.developer), ''), NULLIF(TRIM(m.developer), ''), '未登记需求人') AS requester,
            COALESCE(NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), ''), '未分配') AS designer,
            CASE
                WHEN COALESCE(t.task_status, m.artwork_status, '') IN ('returned', '已打回') THEN 'returned'
                WHEN {done} THEN 'done'
                WHEN COALESCE(NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), ''), '未分配')
                     IN ('未分配', '待分配', '无', '不做', '先不做') THEN 'unassigned'
                ELSE 'pending'
            END AS state,
            DATE(t.confirmed_at) AS submitted_on,
            DATE({done_at}) AS completed_on,
            DATE(t.assigned_at) AS assigned_on,
            1 AS quantity
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE t.sku IS NOT NULL AND TRIM(t.sku) <> ''
          AND (
            (COALESCE(t.artwork_required, m.artwork_required, 0) = 1
             AND COALESCE(t.task_status, m.artwork_status, '') NOT IN ('unconfirmed', 'not_required', '无需作图'))
            OR COALESCE(t.task_status, m.artwork_status, '') IN ('returned', '已打回')
          )
        ) progress WHERE state <> 'unassigned' OR NOT assignment_child
    """)


def unsubmitted_sql():
    
    done = q._artwork_done_full_expr("m.sku")
    return text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(10000) */ m.sku, COALESCE(m.product_name, '') AS product_name,
            COALESCE(NULLIF(TRIM(t.developer), ''), NULLIF(TRIM(m.developer), ''), p.developer, '未登记需求人') AS requester,
            '未分配' AS designer, 'unsubmitted' AS state,
            DATE(FROM_UNIXTIME(p.created_ts)) AS created_on,
            NULL AS submitted_on, NULL AS completed_on, NULL AS assigned_on, 1 AS quantity
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        JOIN (SELECT sku, MIN(NULLIF(create_time, 0)) AS created_ts,
                     MIN(NULLIF(TRIM(product_developer), '')) AS developer
              FROM {PRODUCTS_TABLE} GROUP BY sku) p ON p.sku = m.sku
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
        WHERE m.sku IS NOT NULL AND TRIM(m.sku) <> ''
          AND COALESCE(t.artwork_required, m.artwork_required) IS NULL
          AND COALESCE(t.task_status, m.artwork_status, '') NOT IN
              ('returned', '已打回', 'not_required', '无需作图', 'revision_pending')
          AND COALESCE(NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), ''), '未分配')
              IN ('未分配', '待分配', '无', '不做', '先不做')
          AND NOT COALESCE({done}, 0)
    """)


def _day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date) or value is None:
        return value
    return date.fromisoformat(str(value)[:10])


def summarize(rows, period, anchor):
    start, end = period_bounds(period, anchor)
    previous_start, previous_end = period_bounds(period, start - timedelta(days=1))
    month_start, _ = period_bounds('month', anchor)
    previous_month_start, previous_month_end = period_bounds('month', month_start - timedelta(days=1))
    periods = []
    cursor = start
    for _ in range(12):
        first, last = period_bounds(period, cursor)
        periods.append({"start": first.isoformat(), "end": (last - timedelta(days=1)).isoformat(),
                        "submitted": 0, "completed": 0})
        cursor = first - timedelta(days=1)
    buckets = {p["start"]: p for p in periods}
    fields = ("total", "unsubmitted", "unassigned", "pending", "returned", "done", "submitted", "completed", "aged")
    totals = dict.fromkeys(fields, 0)
    people = {"requesters": {}, "designers": {}}
    missing = {"submitted": 0, "completed": 0}
    aging = {state: {"aged": 0, "unknown": 0, "maxDays": 0} for state in ("unsubmitted", "unassigned", "pending", "returned")}
    for row in rows:
        n = int(row["quantity"])
        state = row["state"]
        submitted = _day(row["submitted_on"])
        
        completed = _day(row["completed_on"]) if state == "done" else None
        counts = dict.fromkeys(fields, 0)
        counts["total"] = counts[state] = n
        if state in aging:
            stage_date = _day(row.get({"unsubmitted": "created_on", "unassigned": "submitted_on", "pending": "assigned_on", "returned": "returned_on"}[state]))
            days = max((date.today() - stage_date).days, 0) if stage_date else None
            if days is None:
                aging[state]["unknown"] += n
            else:
                aging[state]["maxDays"] = max(aging[state]["maxDays"], days)
                if days >= 7:
                    aging[state]["aged"] += n
                    counts["aged"] += n
        for key, day in (("submitted", submitted), ("completed", completed)):
            if state == "unsubmitted":
                continue
            if day is None:
                if key == "submitted" or state == "done":
                    missing[key] += n
                continue
            if start <= day < end:
                counts[key] += n
            if periods[-1]["start"] <= day.isoformat() < end.isoformat():
                bucket = buckets[period_bounds(period, day)[0].isoformat()]
                bucket[key] += n
        for field in fields:
            totals[field] += counts[field]
        for dimension, column in (("requesters", "requester"), ("designers", "designer")):
            name = row[column]
            if dimension == "designers" and name in ad.ARTWORK_INVALID_DESIGNER_PLACEHOLDERS:
                name = "未分配"
            person = people[dimension].setdefault(name, {"name": name, "previousCompleted": 0, "previousMonthCompleted": 0, **dict.fromkeys(fields, 0)})
            if completed and previous_start <= completed < previous_end:
                person['previousCompleted'] += n
            if completed and previous_month_start <= completed < previous_month_end:
                person['previousMonthCompleted'] += n
            for field in fields:
                person[field] += counts[field]
    return {
        "ok": True, "period": period, "start": start.isoformat(),
        "end": (end - timedelta(days=1)).isoformat(), "totals": totals,
        "missingDates": missing, "periods": periods,
        "aging": aging,
        "comparison": {"previousStart": previous_start.isoformat(), "previousEnd": (previous_end-timedelta(days=1)).isoformat(),
                       "previousMonth": previous_month_start.isoformat()[:7]},
        **{key: sorted(value.values(), key=lambda p: (-p["completed"], -p["pending"], p["name"]))
           for key, value in people.items()},
        "updatedAt": datetime.now().isoformat(timespec="seconds"),
    }


def filter_active_people(result, active_names):
    """Filter both personnel views; never mutate the shared aggregate cache."""
    names = {name.strip() for name in active_names if name and name.strip()}
    return {**result, **{dimension: [p for p in result[dimension] if p["name"] in names]
                        for dimension in ("requesters", "designers")}}


def filter_public_skus(rows):
    """The public bulk-listing dashboard only counts SKUs containing PH (case-insensitive)."""
    return [row for row in rows if 'PH' in str(row.get('sku') or '').upper()]



INTAKE_EXCLUDED_TAGS = {'907725351556795580': '弃用产品（不再上架）',
                        '907740493954506370': '产品侵权'}


def excluded_intake_skus(products):
    excluded = set()
    for product in products:
        tags = product.get('global_tags')
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except (ValueError, TypeError):
                continue
        if not isinstance(tags, list):
            continue
        if any(isinstance(tag, dict) and (
            str(tag.get('global_tag_id', '')) in INTAKE_EXCLUDED_TAGS
            or tag.get('tag_name') in INTAKE_EXCLUDED_TAGS.values()) for tag in tags):
            excluded.add(str(product['sku']).strip().upper())
    return excluded


def filter_intake_tags(rows, excluded):
    return [row for row in rows if row['state'] != 'unsubmitted'
            or str(row['sku']).strip().upper() not in excluded]


def get_records(engine, *, include_precision=False):
    
    key = "public-overview-records-v6-intake-tags"
    cached = ad.get_cached_artwork_manager(key)
    if cached is not None:
        return cached if include_precision else filter_public_skus(cached)
    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(overview_sql()).mappings()]
        rows.extend(dict(row) for row in conn.execute(unsubmitted_sql()).mappings())
        products = conn.execute(text(f"SELECT /*+ MAX_EXECUTION_TIME(10000) */ sku, global_tags FROM {PRODUCTS_TABLE} WHERE global_tags IS NOT NULL")).mappings()
        rows = filter_intake_tags(rows, excluded_intake_skus(products))
    ad.set_cached_artwork_manager(key, rows)
    return rows if include_precision else filter_public_skus(rows)


def precision_members(db):
    from auth.dept_head import get_department_member_full_names_by_name
    from listing.services.legacy_product_scope import LEGACY_SKU_PREFIXES_BY_TEAM
    groups = {group: set(get_department_member_full_names_by_name(group, db))
              for group in LEGACY_SKU_PREFIXES_BY_TEAM}
    
    return {group: {name for name in names if sum(name in v for v in groups.values()) == 1}
            for group, names in groups.items()}


def precision_records(rows, members, requester=None):
    names = set().union(*members.values()) if members else set()
    return [row for row in requester_records(rows, requester)
            if row['requester'] in names and 'PH' not in str(row.get('sku') or '').upper()]


def get_precision_overview(engine, period, anchor, intake_scope, members, requester=None):
    rows = scoped_records(precision_records(get_records(engine, include_precision=True), members, requester), intake_scope)
    result = summarize(rows, period, anchor)
    result['teams'] = [{"name": group, **summarize([r for r in rows if r['requester'] in names], period, anchor)['totals']}
                       for group, names in members.items()]
    for person in result['requesters']:
        person['designers'] = sorted({r['designer'] for r in rows if r['requester'] == person['name']
                                     and r['state'] != 'unsubmitted' and r['designer'] not in ad.ARTWORK_INVALID_DESIGNER_PLACEHOLDERS})
    return result


def scoped_records(rows, intake_scope):
    if intake_scope == "all":
        return rows
    start = date.today().replace(month=1, day=1)
    return [row for row in rows if row["state"] != "unsubmitted"
            or (_day(row.get("created_on")) is not None and start <= _day(row["created_on"]) <= date.today())]


def requester_records(rows, requester=None):
    if requester is None:
        return rows
    names = {requester} if isinstance(requester, str) else set(requester)
    return [row for row in rows if row["requester"] in names]


def get_overview(engine, period, anchor, intake_scope="year", requester=None, include_all=False):
    records = get_records(engine, include_precision=True) if include_all else get_records(engine)
    rows = requester_records(records, requester)
    result = summarize(scoped_records(rows, intake_scope), period, anchor)
    result["intakeScope"] = intake_scope
    result["unsubmittedUnknownDates"] = sum(1 for row in rows if row["state"] == "unsubmitted" and not row.get("created_on"))
    return result


def get_details(engine, *, state, intake_scope, dimension, person, aged_only, page, requester=None, precision=None,
                include_all=False, period="month", anchor=None):
    records = (requester_records(get_records(engine, include_precision=True), requester) if include_all else
               precision_records(get_records(engine, include_precision=True), precision, requester)
               if precision is not None else requester_records(get_records(engine), requester))
    rows = scoped_records(records, intake_scope)
    if state in {"submitted", "completed"}:
        start, end = period_bounds(period, anchor or date.today())
        key = "submitted_on" if state == "submitted" else "completed_on"
        rows = [row for row in rows if row["state"] != "unsubmitted" and
                (state != "completed" or row["state"] == "done") and
                _day(row.get(key)) is not None and start <= _day(row[key]) < end]
    else:
        rows = [row for row in rows if row["state"] != "unsubmitted"] if state == "submitted_all" else [row for row in rows if row["state"] == state]
    if person:
        column = "requester" if dimension == "requesters" else "designer"
        rows = [row for row in rows if row[column] == person]
    items = []
    date_key = {"unsubmitted": "created_on", "unassigned": "submitted_on", "pending": "assigned_on", "returned": "returned_on",
                "submitted_all": "submitted_on", "submitted": "submitted_on", "completed": "completed_on", "done": "completed_on"}[state]
    for row in rows:
        stage_date = _day(row.get(date_key))
        days = max((date.today() - stage_date).days, 0) if stage_date else None
        if aged_only and (days is None or days < 7):
            continue
        
        items.append({"sku": row["sku"], "productName": row["product_name"],
                      "requester": row["requester"], "designer": row["designer"],
                      "state": row["state"],
                      "stageDate": stage_date.isoformat() if stage_date else None, "waitingDays": days})
    items.sort(key=lambda item: (-(item["waitingDays"] if item["waitingDays"] is not None else -1), item["sku"]))
    return {"ok": True, "items": items[(page - 1) * 30:page * 30], "total": len(items), "page": page, "pageSize": 30}
