"""Persist the artwork demand submitter separately from product ownership."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import bindparam, text


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    return value if isinstance(value, dict) else {}


def requester_snapshot(user):
    return {"portal_user_id": int(user.id), "name": (user.full_name or "").strip()}


def record_requester(conn, skus, requester):
    """Merge into locked tasks in the same transaction as the demand change."""
    if requester is None or not skus:
        return
    identity = dict(requester)
    identity["portal_user_id"] = int(identity["portal_user_id"])
    identity["submitted_at"] = datetime.now(timezone(timedelta(hours=8))).isoformat()
    lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
    rows = conn.execute(text(
        "SELECT sku, source_json FROM listing_artwork_tasks "
        f"WHERE sku IN :skus ORDER BY sku{lock}"
    ).bindparams(bindparam("skus", expanding=True)), {"skus": sorted(set(skus))}).mappings().all()
    updates = []
    for row in rows:
        source = _object(row["source_json"])
        source["artwork_requester"] = identity
        updates.append({"sku": row["sku"], "source": json.dumps(source, ensure_ascii=False)})
    if updates:
        conn.execute(text("UPDATE listing_artwork_tasks SET source_json=:source WHERE sku=:sku"), updates)


def _requester_from_event(row, sku, group_id=None):
    from listing.services.artwork_dashboard import normalize_artwork_required_value

    detail = _object(row.get("event_detail"))
    kind = row.get("event_type")
    if kind == "OPS_ARTWORK_REQUIRED":
        valid = (row.get("sku") == sku and not detail.get("statusUntouched")
                 and normalize_artwork_required_value(detail.get("status")) == 1)
    elif kind == "OPS_ARTWORK_REQUIRED_BATCH":
        valid = (sku in (detail.get("skus") or [])
                 and normalize_artwork_required_value(detail.get("status")) == 1)
    elif kind in {"GROUP_CREATE", "GROUP_UPDATE"}:
        valid = bool(group_id and row.get("group_id") == group_id
                     and sku in (detail.get("skus") or []))
        if valid and kind == "GROUP_UPDATE":
            
            
            return {"portal_user_id": None, "name": ""}
    else:
        valid = (kind == "OPS_CLICK" and row.get("sku") == sku
                 and row.get("event_title") == "运营补充作图资料并重新提交")
    if not valid:
        return None
    uid = row.get("actor_uid")
    
    if not str(uid or "").isdigit():
        return {"portal_user_id": None, "name": str(row.get("actor") or "").strip()}
    return {"portal_user_id": int(uid), "name": str(row.get("actor") or "").strip()}


def _legacy_requester(engine, sku, group_id):
    with engine.connect() as conn:
        return _legacy_requester_in_transaction(conn, sku, group_id)


def _legacy_requester_in_transaction(conn, sku, group_id):
    columns = "id, sku, group_id, event_type, event_title, event_detail, actor, actor_uid"
    rows = list(conn.execute(text(
        f"SELECT {columns} FROM listing_product_events WHERE sku=:sku "
        "AND event_type IN ('OPS_ARTWORK_REQUIRED','OPS_CLICK') ORDER BY id DESC LIMIT 100"
    ), {"sku": sku}).mappings())
    if group_id:
        rows.extend(conn.execute(text(
            f"SELECT {columns} FROM listing_product_events WHERE group_id=:group_id "
            "AND event_type IN ('GROUP_CREATE','GROUP_UPDATE') ORDER BY id DESC LIMIT 100"
        ), {"group_id": group_id}).mappings())
    if conn.dialect.name == "mysql":
        contains = ("JSON_CONTAINS(JSON_EXTRACT(CASE WHEN JSON_VALID(event_detail) "
                    "THEN event_detail ELSE '{}' END, '$.skus'), JSON_QUOTE(:sku))")
    else:
        contains = ("EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(event_detail) "
                    "THEN event_detail ELSE '{}' END, '$.skus') WHERE value=:sku)")
    rows.extend(conn.execute(text(
        f"SELECT {columns} FROM listing_product_events "
        f"WHERE event_type='OPS_ARTWORK_REQUIRED_BATCH' AND {contains} ORDER BY id DESC LIMIT 100"
    ), {"sku": sku}).mappings())
    for row in sorted(rows, key=lambda item: item["id"], reverse=True):
        identity = _requester_from_event(row, sku, group_id)
        if identity is not None:
            return identity
    return None


def is_current_requester(conn, sku, portal_user_id, *, lock=True):
    """Authorize only the recorded submitting account, in the caller's transaction."""
    suffix = " FOR UPDATE" if lock and conn.dialect.name == "mysql" else ""
    row = conn.execute(text(
        "SELECT source_json FROM listing_artwork_tasks WHERE sku=:sku" + suffix
    ), {"sku": sku}).mappings().first()
    if row is None:
        return False
    identity = _object(row["source_json"]).get("artwork_requester")
    if identity is None:
        groups = conn.execute(text(
            "SELECT m.group_id FROM listing_artwork_group_members m "
            "JOIN listing_artwork_groups g ON g.id=m.group_id "
            "WHERE m.sku=:sku AND g.status='active' LIMIT 2"
        ), {"sku": sku}).scalars().all()
        if len(groups) > 1:
            return False
        identity = _legacy_requester_in_transaction(conn, sku, groups[0] if groups else None)
    uid = _object(identity).get("portal_user_id")
    return (str(uid or "").isdigit() and int(uid) > 0
            and str(portal_user_id or "").isdigit() and int(uid) == int(portal_user_id))


def _resolve_user(identity):
    import database
    from auth.models import User
    from feishu.user_map import get_feishu_uid

    uid = identity.get("portal_user_id")
    result = {"name": identity.get("name") or "", "user_id": "",
              "portal_user_id": None, "error": "未找到可核实的作图需求提交账号"}
    if not str(uid or "").isdigit():
        return result
    with database.SessionLocal() as db:
        user = db.query(User.id, User.full_name, User.username, User.is_active).filter(User.id == int(uid)).first()
        if user is None or not user.is_active:
            result["error"] = "作图需求提交人账号已停用，待确认记录已保留"
            return result
        result.update(name=user.full_name or result["name"], portal_user_id=user.id)
        result["user_id"] = get_feishu_uid(user.username) or ""
    result["error"] = None if result["user_id"] else "提交人未匹配到在职飞书账号，待确认记录已保留"
    return result


def resolve_review_recipient(engine, *, sku, source_json=None, group_id=None):
    """Never infer the requester from the developer, assigned artist or uploader."""
    identity = _object(source_json).get("artwork_requester")
    if not isinstance(identity, dict):
        identity = _legacy_requester(engine, sku, group_id)
    if identity is None:
        return {"name": "", "user_id": "", "portal_user_id": None,
                "error": "未记录作图需求提交人，待确认记录已保留，请联系负责人核对"}
    return _resolve_user(identity)


UNRECORDED_SUBMITTER = "未记录提交账号"


def _local_time(value, *, end_of_day=False):
    try:
        raw = str(value or "").strip()
        at = datetime.fromisoformat(raw)
        if at.tzinfo is not None:
            at = at.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
        if end_of_day and len(raw) == 10:
            at = at.replace(hour=23, minute=59, second=59, microsecond=999999)
        return at
    except ValueError:
        return None


def submission_names(engine, completions):
    """Batch historical attribution for (SKU, completion time), without owner fallback.

    Keep departed users' recorded names. Notification recipient eligibility is
    deliberately not used for a historical performance export.
    """
    cutoffs = {key: _local_time(key[1], end_of_day=True) for key in completions if key[0]}
    evidence = {sku: [] for sku, _ in cutoffs}
    valid_times = [at for at in cutoffs.values() if at is not None]
    if not valid_times:
        return {key: UNRECORDED_SUBMITTER for key in cutoffs}

    def add(sku, at, rank, identity):
        if sku not in evidence or at is None:
            return
        uid = identity.get("portal_user_id")
        name = UNRECORDED_SUBMITTER
        if str(uid or "").isdigit() and int(uid) > 0:
            name = str(identity.get("name") or "").strip() or f"账号 #{uid}"
        evidence[sku].append((at, rank, name))

    with engine.connect() as conn:
        tasks = conn.execute(text(
            "SELECT sku, source_json FROM listing_artwork_tasks WHERE sku IN :skus"
        ).bindparams(bindparam("skus", expanding=True)), {"skus": list(evidence)}).mappings()
        for task in tasks:
            identity = _object(_object(task["source_json"]).get("artwork_requester"))
            add(task["sku"], _local_time(identity.get("submitted_at")), float("inf"), identity)

        
        
        events = conn.execute(text(
            "SELECT id, sku, event_type, event_title, event_detail, actor, actor_uid, occurred_at "
            "FROM listing_product_events WHERE event_type IN "
            "('OPS_ARTWORK_REQUIRED','OPS_ARTWORK_REQUIRED_BATCH','GROUP_CREATE','GROUP_UPDATE','OPS_CLICK') "
            "AND occurred_at <= :cutoff"
        ), {"cutoff": max(valid_times)}).mappings()
        from listing.services.artwork_dashboard import normalize_artwork_required_value

        for event in events:
            detail = _object(event["event_detail"])
            kind = event["event_type"]
            if kind in {"OPS_ARTWORK_REQUIRED", "OPS_ARTWORK_REQUIRED_BATCH"}:
                if detail.get("statusUntouched") or normalize_artwork_required_value(detail.get("status")) != 1:
                    continue
                targets = detail.get("skus") if kind.endswith("_BATCH") else [event["sku"]]
                if kind == "OPS_ARTWORK_REQUIRED" and isinstance(detail.get("cascadedSkus"), list):
                    targets += detail["cascadedSkus"]
            elif kind in {"GROUP_CREATE", "GROUP_UPDATE"}:
                targets = detail.get("skus")
            elif event["event_title"] == "运营补充作图资料并重新提交":
                targets = [event["sku"]]
            else:
                continue
            if not isinstance(targets, list):
                continue
            identity = {"portal_user_id": event["actor_uid"], "name": event["actor"]}
            if kind == "GROUP_UPDATE":
                
                identity = {}
            for sku in targets:
                if isinstance(sku, str):
                    add(sku, _local_time(event["occurred_at"]), event["id"], identity)

    result = {}
    for key, cutoff in cutoffs.items():
        candidates = [item for item in evidence[key[0]] if cutoff is not None and item[0] <= cutoff]
        result[key] = max(candidates, default=(None, 0, UNRECORDED_SUBMITTER))[2]
    return result
