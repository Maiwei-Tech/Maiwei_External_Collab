"""PH artwork decisions: 15 calendar days after purchase, atomic ownership + receipt.

The Lingxing mirror is intentionally not rewritten. The master ownership override
and immutable event are committed together in MySQL; Portal only stores activation.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text
from database import SessionLocal

TZ = ZoneInfo("Asia/Shanghai")
RECEIVER = "演示人员049"
MARKER = "artwork_deadline_transfer"
EVENT = "PRODUCT_DEVELOPER_TRANSFER"
JOB_ID = "listing_artwork_deadline"
MAX_TRACKED_AGE_DAYS = 90
DEADLINE_DAYS = 15
MAX_CANDIDATES = 20000
ENTRY = "COALESCE(NULLIF(p.create_time, 0), UNIX_TIMESTAMP(m.created_at))"
OVERRIDE = f"JSON_EXTRACT(m.source_json, '$.{MARKER}')"
DEVELOPER = "COALESCE(NULLIF(TRIM(m.developer),''), p.product_developer)"
FROM_SQL = """
FROM listing_product_master m
LEFT JOIN productList p ON p.sku=m.sku AND p.id=(SELECT MAX(pick.id) FROM productList pick WHERE pick.sku=m.sku)
LEFT JOIN listing_artwork_tasks t ON t.sku=m.sku
"""

UNCONFIRMED = """
m.artwork_required IS NULL AND t.artwork_required IS NULL
AND COALESCE(t.task_status, m.artwork_status, 'unconfirmed') IN ('unconfirmed','unassigned','')
AND COALESCE(NULLIF(TRIM(t.designer),''), NULLIF(TRIM(m.designer),''),'未分配') IN ('未分配','待分配')
"""


def now():
    return datetime.now(TZ).replace(tzinfo=None)


def iso(value):
    return value.replace(tzinfo=TZ).isoformat() if value else None


def as_object(value):
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}


def transfer_marker(value):
    return as_object(value).get(MARKER) or {}


def due_at(row):
    purchased = row.get("purchased_at")
    return purchased + timedelta(days=DEADLINE_DAYS) if purchased else None


def snapshot(row):
    fields = ["first_purchase", DEADLINE_DAYS, row["sku"], row.get("developer"),
              str(row.get("entered_timestamp")), str(row.get("purchased_at"))]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def public_row(row, activated_at, clock):
    due = due_at(row)
    receipt = transfer_marker(row.get("source_json"))
    state = ("transferred" if receipt else "unknown_date" if due is None else
             "history" if due <= clock and (activated_at is None or due <= activated_at) else
             "overdue" if due <= clock else "pending")
    return {"sku": row["sku"], "product_name": row.get("product_name"),
            "developer": row.get("developer"),
            "purchased_at": receipt.get("purchased_at") if receipt else iso(row.get("purchased_at")),
            "deadline_at": receipt.get("deadline_at") if receipt else iso(due), "state": state,
            "snapshot": snapshot(row), "transfer": receipt or None}


def candidate_sql(*, scope=None, state="pending", activated_at=None, clock=None, skus=None):
    from listing.queries import _artwork_done_full_expr
    clock = clock or now()
    clauses = ["m.sku LIKE '%PH%'", "m.sku NOT LIKE '%-%'"]
    params = {}
    if scope is not None:
        if not scope:
            clauses.append("1=0")
        else:
            clauses.append(f"({DEVELOPER} IN :scope OR JSON_UNQUOTE(JSON_EXTRACT(m.source_json, "
                           "'$.artwork_deadline_transfer.original_developer')) IN :scope)"
                           if state == "transferred" else f"{DEVELOPER} IN :scope")
            params["scope"] = sorted(scope)
    if skus is not None:
        clauses.append("m.sku IN :skus")
        params["skus"] = skus
    if state == "transferred":
        clauses.append(f"{OVERRIDE} IS NOT NULL")
    else:
        clauses.extend([f"{OVERRIDE} IS NULL", UNCONFIRMED,
                        f"NOT {_artwork_done_full_expr('m.sku')}"])
        
        
        params["created_since"] = (clock - timedelta(days=MAX_TRACKED_AGE_DAYS)).replace(tzinfo=TZ).timestamp()
        clauses.append(f"({ENTRY} IS NULL OR {ENTRY} <= 0 OR {ENTRY} >= :created_since)")
    return " AND ".join(clauses), params


def statement(sql, params):
    stmt = text(sql)
    for name in ("scope", "skus"):
        if name in params:
            stmt = stmt.bindparams(bindparam(name, expanding=True))
    return stmt


def load_page(engine, *, scope=None, state="pending", activated_at=None, page=1, size=50, skus=None, clock=None):
    from listing.services.artwork_deadline_purchase import load_first_purchases

    clock = clock or now()
    where, params = candidate_sql(scope=scope, state=state, activated_at=activated_at, clock=clock, skus=skus)
    with engine.connect() as conn:
        if state == "transferred":
            
            total = conn.execute(statement(f"SELECT COUNT(*) {FROM_SQL} WHERE {where}", params), params).scalar_one()
            rows = conn.execute(statement(
                f"SELECT m.sku, m.product_name, {DEVELOPER} AS developer, m.source_json "
                f"{FROM_SQL} WHERE {where} ORDER BY {ENTRY}, m.sku LIMIT :limit OFFSET :offset", params),
                {**params, "limit": size, "offset": (page - 1) * size}).mappings().all()
            items = [public_row(r, activated_at, clock) for r in rows]
            return {"items": items, "total": total, "page": page, "size": size, "server_now": iso(clock)}
        rows = conn.execute(statement(
            f"SELECT m.sku, m.product_name, {DEVELOPER} AS developer, m.source_json, {ENTRY} AS entered_timestamp, "
            "p.id AS product_id, COALESCE(p.is_combo,m.is_combo,0) AS is_combo, COALESCE(p.sku_list,m.sku_list) AS sku_list "
            f"{FROM_SQL} WHERE {where} ORDER BY {ENTRY}, m.sku LIMIT :limit", params),
            {**params, "limit": MAX_CANDIDATES + 1}).mappings().all()
        if len(rows) > MAX_CANDIDATES:
            raise ValueError("作图期限候选超过 20000 条，请缩小查询范围或联系管理员核查")
        purchases = load_first_purchases(conn, rows, clock)
    
    
    items = [public_row({**r, "purchased_at": purchases.get(r["sku"])}, activated_at, clock) for r in rows]
    if state in ("history", "overdue"):
        items = [item for item in items if item["state"] == state]
    items.sort(key=lambda item: (item["purchased_at"] or "", item["sku"]))
    total = len(items)
    return {"items": items[(page - 1) * size:page * size], "total": total,
            "page": page, "size": size, "server_now": iso(clock)}


def receiver(db, policy=None):
    from auth.models import User
    query = db.query(User).filter(User.is_active.is_(True), User.full_name == RECEIVER)
    if policy is not None:
        query = query.filter(User.id == policy.receiver_id)
    rows = query.all()
    if len(rows) != 1:
        raise ValueError("无法唯一匹配在职接收人演示人员049，请管理员核对账号后再启用或移交")
    return rows[0]


def owner_ids(db):
    from auth.models import User
    from ops_opening.source import unique_names
    return unique_names(db, {uid for (uid,) in db.query(User.id).all()})


def transfer_one(engine, *, sku, expected_snapshot, activated_at, target_id, owners,
                 actor_id=None, actor_name="系统", historical=False, clock=None):
    from listing.services.artwork_deadline_purchase import load_first_purchases

    clock = clock or now()
    with engine.begin() as conn:
        conn.execute(text("SET innodb_lock_wait_timeout = 8"))
        
        locked = conn.execute(text("SELECT sku, source_json FROM listing_product_master WHERE sku=:sku FOR UPDATE"),
                              {"sku": sku}).mappings().first()
        if not locked:
            raise ValueError("产品不存在")
        existing = transfer_marker(locked["source_json"])
        if existing:
            return {"sku": sku, "status": "already_transferred", "transfer": existing}
        where, params = candidate_sql(state="history" if historical else "overdue",
                                     activated_at=activated_at, clock=clock, skus=[sku])
        row = conn.execute(statement(
            f"SELECT m.sku, m.product_name, {DEVELOPER} AS developer, m.source_json, {ENTRY} AS entered_timestamp, "
            "p.id AS product_id, COALESCE(p.is_combo,m.is_combo,0) AS is_combo, COALESCE(p.sku_list,m.sku_list) AS sku_list "
            f"{FROM_SQL} WHERE {where} FOR UPDATE", params), params).mappings().first()
        if not row:
            raise ValueError("产品已确认作图、尚未到期或不在本次处理范围，请刷新名单")
        purchases = load_first_purchases(conn, [row], clock, lock=True)
        row = {**row, "purchased_at": purchases.get(sku)}
        if public_row(row, activated_at, clock)["state"] != ("history" if historical else "overdue"):
            raise ValueError("产品尚未采购下单、尚未到期或不在本次处理范围，请刷新名单")
        if expected_snapshot and expected_snapshot != snapshot(row):
            raise ValueError("产品归属或采购下单时间已变更，请刷新名单后重新确认")
        original = owners.get(str(row.get("developer") or "").strip().casefold())
        if original is None or original == target_id:
            raise ValueError("原开发人无法唯一匹配，或已是演示人员049，未执行移交")
        due = due_at(row)
        receipt = {"sku": sku, "original_user_id": original, "original_developer": row["developer"],
                   "receiver_id": target_id, "receiver": RECEIVER, "deadline_at": iso(due),
                   "purchased_at": iso(row["purchased_at"]), "deadline_basis": "first_purchase",
                   "deadline_days": DEADLINE_DAYS,
                   "week_start": (due.date() - timedelta(days=due.weekday())).isoformat(),
                   "transferred_at": iso(clock), "historical": historical,
                   "actor_id": actor_id, "actor_name": actor_name, "quantity": 1}
        payload = json.dumps(receipt, ensure_ascii=False)
        conn.execute(text(f"UPDATE listing_product_master SET developer=:receiver, developer_uid=NULL, "
                          f"source_json=JSON_SET(COALESCE(source_json,JSON_OBJECT()), '$.{MARKER}', JSON_EXTRACT(:payload,'$')), "
                          "updated_at=:clock WHERE sku=:sku"),
                     {"receiver": RECEIVER, "payload": payload, "clock": clock, "sku": sku})
        conn.execute(text("UPDATE listing_artwork_tasks SET developer=:receiver, updated_at=:clock WHERE sku=:sku"),
                     {"receiver": RECEIVER, "clock": clock, "sku": sku})
        
        conn.execute(text("INSERT INTO listing_product_events "
                          "(sku,event_type,source_key,actor,actor_uid,event_title,event_detail,occurred_at) "
                          "VALUES (:sku,:event,:key,:actor,:uid,:title,:payload,:clock)"),
                     {"sku": sku, "event": EVENT, "key": f"artwork-deadline:{sku}", "actor": actor_name,
                      "uid": str(actor_id) if actor_id else None, "title": "铺货作图确认逾期移交及补开登记",
                      "payload": payload, "clock": clock})
    from listing.services.artwork_dashboard import clear_artwork_caches
    clear_artwork_caches()
    return {"sku": sku, "status": "transferred", "transfer": receipt}


def weekly_penalties(engine, employee_ids, week_start: date):
    """Read the immutable receipt, not today's owner or the date the job happened to run."""
    totals = {uid: 0 for uid in employee_ids}
    if not totals:
        return totals
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT event_detail FROM listing_product_events "
                                 "WHERE event_type=:event AND source_key LIKE 'artwork-deadline:%' "
                                 "AND JSON_UNQUOTE(JSON_EXTRACT(event_detail,'$.week_start'))=:week"),
                            {"event": EVENT, "week": week_start.isoformat()}).mappings()
        for row in rows:
            data = as_object(row["event_detail"])
            uid = data.get("original_user_id")
            if uid in totals:
                totals[uid] += 1
    return totals


def opening_adjustments(db, employee_ids, week_start):
    from ops_opening.models import ArtworkDeadlinePolicy
    from listing.db import get_db_engine
    if db.get(ArtworkDeadlinePolicy, 1) is None:
        return {uid: 0 for uid in employee_ids}
    return weekly_penalties(get_db_engine(), employee_ids, week_start)


def assert_transfer_scope(row, owner_scope):
    """Recheck after the same row lock used by transfer; None is a trusted/admin call."""
    owner = row.get("deadline_owner")
    if owner and owner_scope is not None and owner not in owner_scope:
        raise PermissionError("该产品已因作图确认逾期移交，原运营无权继续操作，请刷新列表")


def lock_transfer_scope(conn, sku, owner_scope, *, allow_designer=False):
    if owner_scope is None:
        return
    row = conn.execute(text(
        "SELECT JSON_UNQUOTE(JSON_EXTRACT(source_json, '$.artwork_deadline_transfer.receiver')) AS deadline_owner "
        "FROM listing_product_master WHERE sku=:sku FOR UPDATE"), {"sku": sku}).mappings().first()
    if allow_designer and row and row.get("deadline_owner"):
        designer = conn.execute(text("SELECT designer FROM listing_artwork_tasks WHERE sku=:sku"),
                                {"sku": sku}).scalar()
        if designer and designer in owner_scope:
            return
    assert_transfer_scope(row or {}, owner_scope)


def run_job():
    from listing.db import get_db_engine
    from ops_opening.models import ArtworkDeadlinePolicy
    with SessionLocal() as db:
        policy = db.get(ArtworkDeadlinePolicy, 1)
        if policy is None:
            return {"status": "not_activated", "transferred": 0}
        target = receiver(db, policy)
        owners = owner_ids(db)
        engine = get_db_engine()
        clock = now()
        
        candidates = load_page(engine, state="overdue", activated_at=policy.activated_at,
                               clock=clock, size=MAX_CANDIDATES)["items"]
        completed, skipped = 0, 0
        for item in candidates:
            try:
                result = transfer_one(engine, sku=item["sku"], expected_snapshot=item["snapshot"],
                                      activated_at=policy.activated_at, target_id=target.id,
                                      owners=owners, clock=clock)
                completed += result["status"] == "transferred"
            except ValueError as exc:
                skipped += 1
                logging.getLogger(__name__).warning("artwork_deadline.skipped sku=%s reason=%s", item["sku"], exc)
        return {"transferred": completed, "skipped": skipped}


def register_scheduled_job(*, startup=False, quiet=False):
    from scheduler import get_scheduler
    from scheduler_admin.registry import get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler:
        register_managed_job(scheduler, get_job_definition(JOB_ID), run_job, startup=startup, quiet=quiet)
