"""Save artwork associations and per-SKU demand in a single transaction."""
from __future__ import annotations

import json
import math
from typing import Any, Callable, Dict, Optional, Sequence
from uuid import uuid4

from sqlalchemy import bindparam, inspect, text
from sqlalchemy.engine import Engine

from listing.constants import LISTING_ARTWORK_TASKS_TABLE, LISTING_PRODUCT_EVENTS_TABLE, LISTING_PRODUCT_IMAGES_TABLE, LISTING_PRODUCT_MASTER_TABLE
from listing.services import artwork_dashboard as ad, artwork_groups as ag, artwork_workload as workload
from listing.services import artwork_group_family_sync as family_sync
from listing.services import artwork_group_unlink as group_unlink
from listing.services.artwork_revision_baseline import capture_revision_baselines


def _sets(value: Any) -> float:
    try:
        count = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("每款及整组套数须为 0.25-99，且为 0.25 的倍数") from exc
    if (isinstance(value, bool) or not math.isfinite(count)
            or not 0.25 <= count <= 99 or count * 4 != int(count * 4)):
        raise ValueError("每款及整组套数须为 0.25-99，且为 0.25 的倍数")
    return count


def _prepare_workloads(conn, members, affected, deliverable_type, *, family_changes=None):
    """Validate before demand writes; task locks keep upload/type edits serialized."""
    lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
    tasks = {row["sku"]: dict(row) for row in conn.execute(text(
        f"SELECT * FROM {LISTING_ARTWORK_TASKS_TABLE} WHERE sku IN :skus ORDER BY sku{lock}"
    ).bindparams(bindparam("skus", expanding=True)), {"skus": members}).mappings()}
    snapshots = {sku: workload.workload_from_source(tasks.get(sku, {}).get("source_json")) for sku in members}
    desired = snapshots.copy()
    if deliverable_type is not None:
        for sku in members:
            requested = workload.make_workload(sku, deliverable_type)
            if snapshots[sku] is None or snapshots[sku].get("deliverableType") != deliverable_type:
                desired[sku] = requested
    ag.group_workload_from_members(
        [{"sku": sku, "artworkWorkload": desired[sku]} for sku in members], strict=True)
    if deliverable_type is None:
        return {}
    changed = [sku for sku in members
               if (snapshots[sku] or workload.make_workload(sku, "standard")) != desired[sku]]
    family_workloads = {**(family_changes or {}), **{sku: desired[sku] for sku in changed}}
    if family_workloads:
        ad._validate_family_workload_changes(conn, family_workloads)
    if changed:
        masters = {row["sku"]: dict(row) for row in conn.execute(text(
            f"SELECT * FROM {LISTING_PRODUCT_MASTER_TABLE} WHERE sku IN :skus ORDER BY sku{lock}"
        ).bindparams(bindparam("skus", expanding=True)), {"skus": changed}).mappings()}
        images = set(conn.execute(text(
            f"SELECT sku FROM {LISTING_PRODUCT_IMAGES_TABLE} WHERE sku IN :skus "
            f"AND image_type='artwork' AND status='success' ORDER BY sku{lock}"
        ).bindparams(bindparam("skus", expanding=True)), {"skus": changed}).scalars())
        credits = set()
        if inspect(conn).has_table("listing_artwork_revision_credits"):
            credits = set(conn.execute(text(
                "SELECT sku FROM listing_artwork_revision_credits "
                f"WHERE sku IN :skus ORDER BY sku{lock}"
            ).bindparams(bindparam("skus", expanding=True)), {"skus": changed}).scalars())
        group_history = set()
        if affected:
            rows = conn.execute(text(
                "SELECT id, completed_sets, completed_at, image_json, task_status "
                f"FROM listing_artwork_groups WHERE id IN :ids ORDER BY id{lock}"
            ).bindparams(bindparam("ids", expanding=True)), {"ids": sorted({g["id"] for g in affected})}).mappings()
            historical_ids = {row["id"] for row in rows
                              if row["completed_sets"] or row["completed_at"] or ag._decode_images(row["image_json"])
                              or row["task_status"] in {"done", "completed", "已完成", "已发送"}}
            group_history = {sku for group in affected if group["id"] in historical_ids for sku in group["skus"]}
        for sku in changed:
            task, master = tasks.get(sku, {}), masters.get(sku, {})
            raw = task.get("source_json")
            source = json.loads(raw) if isinstance(raw, str) and raw else (raw or {})
            historical = (
                sku in images or sku in credits or sku in group_history
                or any(task.get(key) for key in ("completed_sets", "credited_sets", "completed_at", "image_uploaded_at"))
                or any(master.get(key) for key in ("image_completed_sets", "image_uploaded_at"))
                or task.get("audited_sets") is not None
                or task.get("task_status") in {"done", "completed", "已完成", "已发送"}
                or any(key.startswith("revision_base") or key.startswith("revision_physical_base") for key in source)
            )
            if historical:
                raise ValueError(f"{sku} 已有作图完成或历史计套记录，不能修改作图类型")
    return desired


def save_group(
    engine: Engine, *, group_type: str, required_sets: Any, skus: Sequence[str],
    member_sets: Optional[Dict[str, float]] = None, group_id: Optional[int] = None,
    operator: str = "", note: Optional[str] = None,
    authorize: Optional[Callable[[list[str]], None]] = None,
    deliverable_type: Optional[str] = None,
    requester: Optional[Dict[str, Any]] = None,
    request_only: bool = False,
    review_history: Optional[Callable[[Optional[int], list[str]], Sequence]] = None,
) -> Dict[str, Any]:
    if request_only:
        if required_sets is not None or member_sets is not None:
            raise ValueError("作图套数由美工主管分配时填写，运营关联商品不需要填写套数")
        return _save_request_group(
            engine, group_type=group_type, skus=skus, group_id=group_id,
            operator=operator, note=note, authorize=authorize,
            deliverable_type=deliverable_type, requester=requester,
            review_history=review_history,
        )
    members = ag._normalize_skus(skus)
    kind, total = ag._validate(group_type, _sets(required_sets), members)
    if member_sets is not None:
        if kind != "variant" or set(member_sets) != set(members):
            raise ValueError("逐款变体 memberSets 必须对应全部所选 SKU；共用套图及组合不接受逐款套数")
        demands = {sku: _sets(member_sets[sku]) for sku in members}
        total = _sets(sum(demands.values()))
    else:
        demands = None

    ag.ensure_tables(engine)
    with engine.begin() as conn:
        
        lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
        found = set(conn.execute(text(
            f"SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} WHERE sku IN :skus ORDER BY sku{lock}"
        ).bindparams(bindparam("skus", expanding=True)), {"skus": members}).scalars())
        missing = [sku for sku in members if sku not in found]
        if missing:
            raise LookupError("以下 SKU 没有统一产品数据: " + ", ".join(missing))
        affected = ag.list_groups(engine, skus=members, connection=conn)
        if group_id is not None and not any(g["id"] == group_id for g in affected):
            affected.append(ag.get_group(engine, group_id, connection=conn))
        overlaps = ag._active_group_rows_for_skus(conn, members)
        target_id = group_id if group_id is not None else (int(overlaps[0]["id"]) if overlaps else None)
        current = next((g for g in affected if g["id"] == target_id), None)
        all_members = ag._normalize_skus([*members, *(sku for g in affected for sku in g["skus"])])
        if authorize is not None:
            authorize(all_members)
        new_workloads = _prepare_workloads(conn, members, affected, deliverable_type)
        existing = ag._fetch_member_required_sets(conn, all_members)
        if demands is None:
            
            demands = {sku: _sets(existing.get(sku, 1 if kind == "variant" else total))
                       for sku in members}
            if kind == "variant":
                total = _sets(sum(demands.values()))

        
        
        physical_limits = {}
        for old in affected:
            if (old["groupType"] == "variant"
                    and all(s in existing for s in old["skus"])
                    and sum(existing[s] for s in old["skus"]) == old["requiredSets"]):
                
                physical_limits.update({s: existing[s] for s in old["skus"]})
        capture_revision_baselines(conn, all_members, physical_limits=physical_limits)
        combo_revision_sku = None
        if (kind in {"combo", "variant_shared"} and current and current["groupType"] == kind
                and total != current["requiredSets"]):
            
            representative = next((s for s in current["skus"] if s in demands), members[0])
            group_completed = float(current["completedSets"] or 0)
            if group_completed > 0:
                physical = ag._fetch_member_revision_completed_sets(conn, [representative])
                target = physical.get(representative, 0) + max(total - group_completed, 0)
            else:
                target = demands[representative] + total - current["requiredSets"]
            demands[representative] = _sets(max(0.25, target))
            if group_completed > 0 and total > max(group_completed, current["requiredSets"]):
                combo_revision_sku = representative
        batches: Dict[float, list[str]] = {}
        demand_changed = (current is None or current["groupType"] != kind
                          or set(current["skus"]) != set(members)
                          or current["requiredSets"] != total
                          or any(existing.get(sku) != demands[sku] for sku in members)
                          or (deliverable_type is not None and deliverable_type !=
                              (current.get("artworkWorkload") or {}).get("deliverableType", "standard")))
        for sku in members:
            batches.setdefault(demands[sku], []).append(sku)
        for count, batch in batches.items():
            result = ad.set_artwork_required_batch(
                engine, skus=batch, status="required", sets=count, note=note,
                cascade_combo=False, connection=conn,
                requester=requester if demand_changed else None,
            )
            if not result["ok"]:
                raise ValueError("成员作图需求未全部保存，关联修改已取消")
        for sku, snapshot in new_workloads.items():
            conn.execute(text(
                f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET source_json = JSON_SET("
                "COALESCE(source_json, JSON_OBJECT()), '$.artwork_workload', JSON_EXTRACT(:workload, '$')), "
                "updated_at=NOW() WHERE sku=:sku"
            ), {"sku": sku, "workload": json.dumps(snapshot, ensure_ascii=False)})
        if combo_revision_sku:
            
            for table, column in ((LISTING_ARTWORK_TASKS_TABLE, "task_status"),
                                  (LISTING_PRODUCT_MASTER_TABLE, "artwork_status")):
                conn.execute(text(f"UPDATE {table} SET {column}='revision_pending' WHERE sku=:sku"),
                             {"sku": combo_revision_sku})
        kwargs = dict(group_type=kind, required_sets=total, skus=members,
                      operator=operator, note=note or "", connection=conn)
        group = (ag.create_group(engine, **kwargs) if group_id is None
                 else ag.update_group(engine, group_id, **kwargs))
        if current:
            added = set(members) - set(current["skus"])
            if added - ag._fetch_member_done_skus(conn, list(added)):
                conn.execute(text("""
                    UPDATE listing_artwork_groups
                    SET task_status = :state
                    WHERE id = :id AND task_status = 'done'
                """), {"id": group["id"], "state": "assigned" if group["designer"] else "unassigned"})
        for old in affected:
            if old["id"] == group["id"] or old["groupType"] != "variant":
                continue
            remaining = [sku for sku in old["skus"] if sku not in members]
            if len(remaining) >= 2:
                counts = ag._fetch_member_required_sets(conn, remaining)
                conn.execute(text("""
                    UPDATE listing_artwork_groups SET required_sets = :total
                    WHERE id = :id AND status = 'active'
                """), {"id": old["id"], "total": sum(counts.get(s, 1) for s in remaining)})
        group = ag.get_group(engine, group["id"], connection=conn)
    ad.clear_artwork_caches()
    return group


def _returned_estimates(conn, tasks, masters):
    """A recorded return/removal after the last estimate/assignment permits regrouping."""
    states = {"returned", "已打回", "unconfirmed", "unassigned", "not_required", "无需作图"}
    candidates = [t["sku"] for t in tasks
                  if group_unlink._has_manager_estimate(t) and t.get("task_status") in states
                  and masters[t["sku"]].get("artwork_status") in states | {None, ""}
                  and not t.get("assigned_at")
                  and not any(ad._designer_engaged(r.get("designer")) or group_unlink._has_completion(r)
                              for r in (t, masters[t["sku"]]))]
    if not candidates or not inspect(conn).has_table(LISTING_PRODUCT_EVENTS_TABLE):
        return {}
    
    lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
    rows = conn.execute(text(f"""
        SELECT sku, id, event_type
        FROM {LISTING_PRODUCT_EVENTS_TABLE} WHERE sku IN :skus
          AND event_type IN ('ARTWORK_RETURNED','ARTWORK_TASK_REMOVED','ARTWORK_RELEASED',
                             'ARTWORK_ASSIGN','ARTWORK_ESTIMATE','ARTWORK_ESTIMATE_ROLLBACK')
        ORDER BY sku, id{lock}
    """).bindparams(bindparam("skus", expanding=True)), {"skus": candidates}).mappings()
    latest = {r["sku"]: r for r in rows}
    return {sku: dict(r) for sku, r in latest.items()
            if r["event_type"] in {"ARTWORK_RETURNED", "ARTWORK_TASK_REMOVED"}}


def _reset_returned_estimates(conn, released, tasks, masters, operator, requester):
    for sku, release in released.items():
        task = tasks[sku]
        raw = task.get("source_json") or {}
        source = json.loads(raw) if isinstance(raw, str) else raw
        detail = dict(releaseEventId=release["id"], releaseEventType=release["event_type"],
                      previousEstimate=source["artwork_estimate"],
                      previousRequiredSets=task.get("required_sets"),
                      previousMasterRequiredSets=masters[sku].get("artwork_required_sets"))
        if release["event_type"] == "ARTWORK_RETURNED":
            detail["returnEventId"] = release["id"]
        conn.execute(text(f"""
            INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE}
              (sku,event_type,source_key,actor,actor_uid,event_title,event_detail,occurred_at)
            VALUES (:sku,'ARTWORK_ESTIMATE_RELEASED',:key,:actor,:uid,:title,:detail,CURRENT_TIMESTAMP)
        """), dict(sku=sku, key="artwork-regroup-return:" + uuid4().hex, actor=operator,
                   uid=(requester or {}).get("portal_user_id"), title="退回或移出后重新关联，原预估留痕并待主管重估",
                   detail=json.dumps(detail, ensure_ascii=False, default=str)))
        conn.execute(text(f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET required_sets=NULL WHERE sku=:sku"), {"sku": sku})
        conn.execute(text(f"UPDATE {LISTING_PRODUCT_MASTER_TABLE} SET artwork_required_sets=NULL WHERE sku=:sku"), {"sku": sku})


def _save_request_group(engine, *, group_type, skus, group_id, operator, note,
                        authorize, deliverable_type, requester, review_history):
    """Operations choose associations; only supervisors allocate their counts."""
    members = ag._normalize_skus(skus)
    kind, _ = ag._validate(group_type, 0, members, allow_unestimated=True)
    ag.ensure_tables(engine)
    with engine.begin() as conn:
        affected = ag.list_groups(engine, skus=members, connection=conn)
        if group_id is not None and not any(g["id"] == group_id for g in affected):
            affected.append(ag.get_group(engine, group_id, connection=conn))
        overlaps = ag._active_group_rows_for_skus(conn, members)
        target_id = group_id if group_id is not None else (int(overlaps[0]["id"]) if overlaps else None)
        current = next((g for g in affected if g["id"] == target_id), None)
        all_members = ag._normalize_skus([*members, *(s for g in affected for s in g["skus"])])
        masters, task_map = family_sync.lock_scope(conn, all_members)
        missing = [sku for sku in all_members if sku not in masters]
        if missing:
            raise LookupError("以下 SKU 没有统一产品数据: " + ", ".join(missing))
        family_sync.validate_group_scope(conn, all_members, affected)
        family_changes = family_sync.planned_children(members, masters, task_map, deliverable_type)
        if authorize is not None:
            authorize(sorted(set(all_members) | set(family_changes)))
        family_sync.validate_passive(conn, family_changes, masters, task_map)
        tasks = [task_map[s] for s in all_members if s in task_map]
        same_membership = bool(current and current["groupType"] == kind
                               and set(current["skus"]) == set(members)
                               and len(affected) == 1)
        released = (_returned_estimates(conn, [t for t in tasks if t["sku"] in members], masters)
                    if not same_membership else {})
        protected = any(
            ad._designer_engaged(t.get("designer")) or t.get("image_uploaded_at")
            or t.get("completed_at") or t.get("completed_sets") or t.get("audited_sets") is not None
            or (group_unlink._has_manager_estimate(t) and t["sku"] not in released)
            for t in tasks
        )
        protected = protected or any(g.get("designer") or g.get("completedSets") or g.get("images") for g in affected)
        if released:
            history_skus = sorted(masters)
            images = conn.execute(text(
                f"SELECT sku FROM {LISTING_PRODUCT_IMAGES_TABLE} WHERE sku IN :skus "
                "AND image_type IN ('artwork','content') LIMIT 1"
            ).bindparams(bindparam("skus", expanding=True)), {"skus": history_skus}).first()
            credits = conn.execute(text(
                "SELECT sku FROM listing_artwork_revision_credits WHERE sku IN :skus LIMIT 1"
            ).bindparams(bindparam("skus", expanding=True)), {"skus": history_skus}).first()
            protected = protected or bool(images or credits) or any(
                group_unlink._has_completion(r) for r in [*task_map.values(), *masters.values()])
            protected = protected or any(
                g.get("completedAt") or g.get("taskStatus") in {"done", "completed", "已完成", "已发送"}
                for g in affected)
            if review_history is None:
                protected = True
            else:
                for gid in [g["id"] for g in affected] or [None]:
                    reviews = review_history(gid, history_skus)
                    protected = protected or reviews is None or bool(reviews)
        if protected and not same_membership:
            raise ValueError("已分配或已有交付记录的商品不能重组，请由美工主管核对现有任务")
        new_workloads = _prepare_workloads(conn, members, affected, deliverable_type, family_changes=family_changes)
        _reset_returned_estimates(conn, released, task_map, masters, operator, requester)
        result = ad.set_artwork_required_batch(
            engine, skus=members, status="required", note=note, connection=conn,
            request_only=True, cascade_combo=False, requester=requester if not same_membership else None,
        )
        if not result["ok"]:
            raise ValueError("成员作图需求未全部保存，关联修改已取消")
        for sku, snapshot in new_workloads.items():
            conn.execute(text(
                f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET source_json=JSON_SET("
                "COALESCE(source_json,JSON_OBJECT()), '$.artwork_workload', JSON_EXTRACT(:workload,'$')) WHERE sku=:sku"
            ), {"sku": sku, "workload": json.dumps(snapshot, ensure_ascii=False)})
        family_sync.persist(conn, family_changes, task_map)
        total = current["requiredSets"] if same_membership else 0
        kwargs = dict(group_type=kind, required_sets=total, skus=members,
                      operator=operator, note=note if note is not None else (current or {}).get("note") or "",
                      connection=conn, allow_unestimated=True)
        group = (ag.create_group(engine, **kwargs) if group_id is None
                 else ag.update_group(engine, group_id, **kwargs))
        if ag.reopen_requested_groups(conn, members):
            group["taskStatus"] = "unassigned"
        group["syncedFamilySkus"] = sorted(family_changes)
    ad.clear_artwork_caches()
    return group
