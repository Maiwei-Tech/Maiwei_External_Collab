"""Synchronize only passive native combo children when an operations group changes type."""
from __future__ import annotations

import json
import re

from sqlalchemy import bindparam, inspect, text

from listing.constants import LISTING_ARTWORK_TASKS_TABLE, LISTING_PRODUCT_IMAGES_TABLE, LISTING_PRODUCT_MASTER_TABLE
from listing.services import artwork_dashboard as ad, artwork_groups as ag, artwork_workload as workload


def lock_scope(conn, members):
    """Lock roots, numeric children and existing group peers in one stable SKU order."""
    roots = sorted({re.sub(r"-\d+$", "", sku) for sku in members})
    params = {"skus": sorted(set(members) | set(roots))}
    clauses = ["sku IN :skus"]
    for index, root in enumerate(roots):
        key = f"family_{index}"
        clauses.append(f"sku LIKE :{key} ESCAPE '!'")
        params[key] = root.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "-%"
    lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
    masters = {row["sku"]: dict(row) for row in conn.execute(text(
        f"SELECT * FROM {LISTING_PRODUCT_MASTER_TABLE} WHERE " + " OR ".join(clauses) + f" ORDER BY sku{lock}"
    ).bindparams(bindparam("skus", expanding=True)), params).mappings()}
    tasks = {row["sku"]: dict(row) for row in conn.execute(text(
        f"SELECT * FROM {LISTING_ARTWORK_TASKS_TABLE} WHERE sku IN :skus ORDER BY sku{lock}"
    ).bindparams(bindparam("skus", expanding=True)), {"skus": sorted(masters)}).mappings()}
    return masters, tasks


def _snapshot(task, sku):
    return workload.workload_from_source(task.get("source_json")) or workload.make_workload(sku, "standard")


def validate_group_scope(conn, members, affected):
    """Reject concurrent regrouping instead of authorizing or validating an old RR snapshot."""
    lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
    rows = conn.execute(text(
        "SELECT g.*, gm.sku AS member_sku FROM listing_artwork_groups g "
        "LEFT JOIN listing_artwork_group_members gm ON gm.group_id=g.id "
        "WHERE g.id IN :ids OR gm.sku IN :skus ORDER BY g.id, gm.sku" + lock
    ).bindparams(bindparam("ids", expanding=True), bindparam("skus", expanding=True)),
        {"ids": [g["id"] for g in affected], "skus": members}).mappings().all()
    old = {g["id"]: g for g in affected}
    current = {}
    for row in rows:
        group = old.get(row["id"])
        if group is None and row["status"] == "active":
            raise ValueError("关联关系已发生变化，请刷新后重新提交")
        if group is not None:
            fresh = ag._group_dict(dict(row), group["members"])
            if any(group[key] != value for key, value in fresh.items()):
                raise ValueError("关联关系已发生变化，请刷新后重新提交")
            current.setdefault(row["id"], set()).add(row["member_sku"])
    if any(current.get(g["id"]) != set(g["skus"]) for g in affected):
        raise ValueError("关联关系已发生变化，请刷新后重新提交")


def planned_children(members, masters, tasks, deliverable_type):
    """A numeric suffix alone does not authorize inheriting a parent's workload."""
    if deliverable_type is None:
        return {}
    selected = set(members)
    changes = {}
    for sku, master in masters.items():
        root = re.sub(r"-\d+$", "", sku)
        if sku in selected or root == sku or root not in selected or masters[root].get("is_combo") != 1:
            continue
        previous = _snapshot(tasks.get(sku, {}), sku)
        desired = workload.make_workload(sku, deliverable_type)
        
        if previous.get("deliverableType") == deliverable_type:
            if _snapshot(tasks.get(root, {}), root).get("deliverableType") != deliverable_type:
                
                
                changes[sku] = previous
            continue
        changes[sku] = desired
    return changes


def validate_passive(conn, changes, masters, tasks):
    if not changes:
        return
    skus = sorted(changes)
    lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
    grouped = set(conn.execute(text(
        "SELECT sku FROM listing_artwork_group_members WHERE sku IN :skus "
        f"ORDER BY sku{lock}"
    ).bindparams(bindparam("skus", expanding=True)), {"skus": skus}).scalars())
    images = set(conn.execute(text(
        f"SELECT sku FROM {LISTING_PRODUCT_IMAGES_TABLE} WHERE sku IN :skus "
        "AND image_type='artwork' AND (status='success' OR status IS NULL) "
        f"ORDER BY sku{lock}"
    ).bindparams(bindparam("skus", expanding=True)), {"skus": skus}).scalars())
    credits = set()
    if inspect(conn).has_table("listing_artwork_revision_credits"):
        credits = set(conn.execute(text(
            f"SELECT sku FROM listing_artwork_revision_credits WHERE sku IN :skus ORDER BY sku{lock}"
        ).bindparams(bindparam("skus", expanding=True)), {"skus": skus}).scalars())
    for sku in skus:
        task, master = tasks.get(sku, {}), masters[sku]
        raw = task.get("source_json") or {}
        source = json.loads(raw) if isinstance(raw, str) else raw
        root = re.sub(r"-\d+$", "", sku)
        independent = (
            sku in grouped or sku in images or sku in credits
            or task.get("artwork_required") is not None or master.get("artwork_required") is not None
            or task.get("required_sets") is not None or master.get("artwork_required_sets") is not None
            or task.get("audited_sets") is not None
            or ad._designer_engaged(task.get("designer")) or ad._designer_engaged(master.get("designer"))
            or any(task.get(key) for key in (
                "confirmed_at", "assigned_at", "image_uploaded_at", "completed_at", "completed_sets", "credited_sets", "revised_at"))
            or any(master.get(key) for key in ("image_uploaded_at", "image_completed_sets"))
            or task.get("task_status") not in (None, "", "unconfirmed")
            or master.get("artwork_status") not in (None, "", "unconfirmed")
            or not isinstance(source, dict)
            or any(key.startswith(("revision_", "artwork_workload_")) for key in source)
            or bool(source.get("artwork_estimate") or source.get("artwork_requester"))
            or _snapshot(task, sku) != _snapshot(tasks.get(root, {}), root)
        )
        if independent:
            raise ValueError(f"组合子件 {sku} 已有独立作图需求、派单或交付记录，不能自动同步类型，请由美工主管核对")


def persist(conn, changes, tasks):
    for sku in sorted(changes):
        encoded = json.dumps(changes[sku], ensure_ascii=False)
        if sku not in tasks:
            
            conn.execute(text(
                f"INSERT INTO {LISTING_ARTWORK_TASKS_TABLE} "
                "(sku, task_status, artwork_required, required_sets, completed_sets, credited_sets, audited_sets, source_json) "
                "VALUES (:sku, 'unconfirmed', NULL, NULL, NULL, 0, NULL, :source)"
            ), {"sku": sku, "source": json.dumps({"artwork_workload": changes[sku]}, ensure_ascii=False)})
        else:
            conn.execute(text(
                f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET source_json=JSON_SET("
                "COALESCE(source_json,JSON_OBJECT()), '$.artwork_workload', JSON_EXTRACT(:workload,'$')) WHERE sku=:sku"
            ), {"sku": sku, "workload": encoded})
