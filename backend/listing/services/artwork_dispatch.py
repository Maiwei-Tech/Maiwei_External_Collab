"""在职美工的首次派单边界、已接任务转派和退回负责人待分配。"""
from __future__ import annotations

import hashlib
import json
import uuid
from sqlalchemy import bindparam, text

from listing import queries as q
from listing.constants import (
    LISTING_ARTWORK_TASKS_TABLE as TASKS,
    LISTING_ARTWORK_GROUPS_TABLE as GROUPS,
    LISTING_ARTWORK_GROUP_MEMBERS_TABLE as MEMBERS,
    LISTING_PRODUCT_MASTER_TABLE as MASTER,
    LISTING_PRODUCT_EVENTS_TABLE as EVENTS,
    biz_line_of,
)
from listing.services import artwork_auto_assign as auto_assign
from listing.services import artwork_dashboard as dashboard
from listing.services.artwork_assign import ArtworkAssignError, _is_assigned_designer


def assignment_roster(db) -> list[dict]:
    """写入使用在职部门名单;部门不可用时不回落到历史人员名单。"""
    try:
        roster = auto_assign.artwork_roster(db)
    except Exception as exc:
        raise ArtworkAssignError("暂时无法读取在职美工名单，请稍后重试", 503) from exc
    return [
        {"name": name, "displayName": dashboard.artwork_designer_display_name(name),
         "businessLine": line}
        for line in ("puhuo", "jingpu") for name in sorted(roster[line])
    ]


def validate_target(roster: list[dict], designer: str, skus=None) -> str:
    target = (designer or "").strip()
    entry = next((row for row in roster if row["name"] == target), None)
    if entry is None:
        raise ArtworkAssignError("请选择当前在职的美工", 422)
    if skus is not None:
        lines = {biz_line_of(sku) for sku in skus if str(sku or "").strip()}
        if len(lines) > 1:
            raise ArtworkAssignError("精铺和铺货任务请分开分配", 422)
        if lines and entry["businessLine"] not in lines:
            raise ArtworkAssignError("首次分配须精铺给精铺美工、铺货给铺货美工；已分配任务请使用转派", 422)
    return target


def _rows(conn, sql, params=None, *, expanding=None, lock=False):
    if lock and conn.dialect.name != "sqlite":
        sql += " FOR UPDATE"
    statement = text(sql)
    if expanding:
        statement = statement.bindparams(bindparam(expanding, expanding=True))
    return [dict(row) for row in conn.execute(statement, params or {}).mappings().all()]


def _owner(value):
    name = str(value or "").strip()
    return name if _is_assigned_designer(name) else ""


def load_subject(conn, *, sku="", group_id=None, lock=False) -> dict:
    sku = str(sku or "").strip()
    if bool(sku) == bool(group_id):
        raise ArtworkAssignError("请提供一个 SKU 或一个关联组", 422)
    if sku:
        matches = _rows(conn, f"SELECT g.id FROM {GROUPS} g JOIN {MEMBERS} gm "
                        "ON gm.group_id = g.id WHERE gm.sku = :sku AND g.status = 'active' ORDER BY g.id",
                        {"sku": sku}, lock=lock)
        if len(matches) > 1:
            raise ArtworkAssignError("SKU 关联了多个活跃作图组，请先核对关联关系", 409)
        group_id = matches[0]["id"] if matches else None
    group = None
    members = []
    if group_id:
        groups = _rows(conn, f"SELECT id, designer, status, task_status, assigned_at, updated_at, "
                       f"completed_sets, required_sets FROM {GROUPS} WHERE id = :id",
                       {"id": int(group_id)}, lock=lock)
        if not groups or groups[0]["status"] != "active":
            raise ArtworkAssignError("作图关联组不存在或已移除", 404)
        group = groups[0]
        members = _rows(conn, f"SELECT id, group_id, sku FROM {MEMBERS} "
                        "WHERE group_id = :id ORDER BY sku", {"id": int(group_id)}, lock=lock)
        skus = sorted({row["sku"] for row in members})
        if not skus:
            raise ArtworkAssignError("关联组没有成员，请刷新后重试", 409)
    else:
        skus = [sku]
    
    tasks = _rows(conn, f"SELECT sku, designer, task_status, artwork_required, assigned_at, updated_at, "
                  f"required_sets, completed_sets, completed_at, image_uploaded_at FROM {TASKS} "
                  "WHERE sku IN :skus ORDER BY sku", {"skus": skus}, expanding="skus", lock=lock)
    masters = _rows(conn, f"SELECT sku, designer, artwork_status, artwork_required, updated_at, "
                    f"image_uploaded_at FROM {MASTER} WHERE sku IN :skus ORDER BY sku",
                    {"skus": skus}, expanding="skus", lock=lock)
    if len(tasks) != len(skus) or len(masters) != len(skus):
        raise ArtworkAssignError("任务资料不完整或不存在，请刷新并核对后重试", 404)
    
    actual_groups = _rows(conn, f"SELECT gm.sku, gm.group_id FROM {MEMBERS} gm JOIN {GROUPS} g "
                         "ON g.id = gm.group_id WHERE gm.sku IN :skus AND g.status = 'active' "
                         "ORDER BY gm.sku, gm.group_id", {"skus": skus}, expanding="skus", lock=lock)
    expected_groups = [{"sku": s, "group_id": group_id} for s in skus] if group_id else []
    if actual_groups != expected_groups:
        raise ArtworkAssignError("作图关联关系已变化，请刷新后重试", 409)
    done = _rows(conn, f"SELECT t.sku, {q._artwork_done_full_expr('t.sku')} AS done "
                 f"FROM {TASKS} t JOIN {MASTER} m ON m.sku = t.sku WHERE t.sku IN :skus ORDER BY t.sku",
                 {"skus": skus}, expanding="skus")
    events = _rows(conn, f"SELECT sku, MAX(id) AS last_event_id FROM {EVENTS} "
                   "WHERE sku IN :skus GROUP BY sku ORDER BY sku", {"skus": skus}, expanding="skus")
    master_by_sku = {row["sku"]: row for row in masters}
    owners = {_owner(t["designer"]) or _owner(master_by_sku[t["sku"]]["designer"]) for t in tasks}
    owners.discard("")
    designer = _owner(group["designer"]) if group else ""
    if not designer and len(owners) == 1:
        designer = next(iter(owners))
    pending = any(t["task_status"] == "revision_pending" for t in tasks)
    completed = not pending and (bool(group and group["task_status"] == "done") or all(row["done"] for row in done))
    blocked = any(
        t["task_status"] in {"cancelled", "not_required", "无需作图", "returned", "已打回", "unconfirmed"}
        or (t["artwork_required"] if t["artwork_required"] is not None else master_by_sku[t["sku"]]["artwork_required"]) != 1
        for t in tasks
    )
    payload = {"group": group, "members": members, "tasks": tasks, "masters": masters,
               "done": done, "events": events}
    token = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()
    return {
        "sku": sku or skus[0], "groupId": group_id, "skus": skus, "designer": designer,
        "assignedAt": str((group or tasks[0]).get("assigned_at") or "") or None,
        "token": token, "_group": group, "_tasks": tasks, "_masters": masters,
        "_owners": owners, "_completed": completed, "_blocked": blocked,
    }


def public_subject(subject):
    return {key: subject[key] for key in ("sku", "groupId", "skus", "designer", "assignedAt", "token")}


def authorize(subject, *, operator, can_manage):
    group_owner = _owner((subject["_group"] or {}).get("designer"))
    if not can_manage and (not operator or subject["designer"] != operator
                           or (not group_owner and subject["_owners"] - {operator})):
        raise ArtworkAssignError("仅当前接单美工、负责人或有效派单代理可处理此任务", 403)


def capabilities(subject):
    allowed = bool(subject["designer"]) and not subject["_blocked"]
    reason = "已完成的任务请直接转派，不能退回待分配" if subject["_completed"] else ""
    if not allowed:
        reason = "任务未分配、已取消或已移出作图需求，不能操作"
    return {"canReassign": allowed, "canRelease": allowed and not subject["_completed"],
            "releaseBlockedReason": reason}


def require_unassigned(conn, *, sku="", group_id=None, business_line=None, expected_skus=None):
    subject = load_subject(conn, sku=sku, group_id=group_id, lock=True)
    if expected_skus is not None and set(subject["skus"]) != set(expected_skus):
        raise ArtworkAssignError("关联组成员已变化，请刷新后重新分配", 409)
    if subject["designer"] or subject["_owners"]:
        raise ArtworkAssignError("任务已分配，请刷新后使用转派", 409)
    if subject["_blocked"] or subject["_completed"]:
        raise ArtworkAssignError("任务已完成或不在待分配队列，请刷新后重试", 409)
    if business_line and any(biz_line_of(s) != business_line for s in subject["skus"]):
        raise ArtworkAssignError("关联组包含不同业务线，精铺和铺货请分开分配", 422)
    return subject


def change_assignment(engine, *, sku="", group_id=None, expected_token, operator,
                      operator_uid=None, can_manage=False, designer=None, reason="", business_line=None):
    release = designer is None
    reason = str(reason or "").strip()
    if release and not reason:
        raise ArtworkAssignError("请填写退回重新分配的原因", 422)
    operation_id = uuid.uuid4().hex
    with engine.begin() as conn:
        subject = load_subject(conn, sku=sku, group_id=group_id, lock=True)
        authorize(subject, operator=operator, can_manage=can_manage)
        if business_line and any(biz_line_of(sku) != business_line for sku in subject["skus"]):
            raise ArtworkAssignError("不能处理另一业务线的作图任务，请联系美工负责人核查", 403)
        if subject["token"] != expected_token:
            raise ArtworkAssignError("任务分配或资料已变化，请刷新后重新操作", 409)
        caps = capabilities(subject)
        if not caps["canReassign"] or (release and not caps["canRelease"]):
            raise ArtworkAssignError(caps["releaseBlockedReason"], 409)
        if designer == subject["designer"]:
            raise ArtworkAssignError("请选择其他美工", 422)
        for task in subject["_tasks"]:
            
            state = task["task_status"]
            if release and state not in {"revision_pending", "done", "completed", "已完成", "已发送"}:
                state = "unassigned"
            params = {"sku": task["sku"], "designer": designer, "state": state}
            conn.execute(text(f"UPDATE {TASKS} SET designer = :designer, task_status = :state, "
                              f"assigned_at = {'NULL' if release else 'CURRENT_TIMESTAMP'}, "
                              "assign_batch_id = NULL, updated_at = CURRENT_TIMESTAMP WHERE sku = :sku"), params)
            
            state_sql = ", artwork_status = :state" if release else ""
            conn.execute(text(f"UPDATE {MASTER} SET designer = :designer{state_sql}, "
                              "updated_at = CURRENT_TIMESTAMP WHERE sku = :sku"), params)
            detail = {"old_designer": task["designer"] or subject["designer"], "new_designer": designer,
                      "designer": designer, "operator": operator, "operator_uid": operator_uid,
                      "reason": reason, "group_id": subject["groupId"], "source": "artwork_dispatch",
                      "previous_group_designer": (subject["_group"] or {}).get("designer"),
                      "completed_sets": task["completed_sets"], "required_sets": task["required_sets"],
                      "previous_task_status": task["task_status"],
                      "group_completed_sets": (subject["_group"] or {}).get("completed_sets")}
            conn.execute(text(f"INSERT INTO {EVENTS} "
                              "(sku, event_type, source_key, actor, event_title, event_detail, occurred_at) "
                              "VALUES (:sku, :kind, :key, :actor, :title, :detail, CURRENT_TIMESTAMP)"), {
                "sku": task["sku"], "kind": "ARTWORK_RELEASED" if release else "ARTWORK_ASSIGN",
                "key": f"artwork_dispatch:{operation_id}:{task['sku']}", "actor": operator,
                "title": "退回负责人重新分配" if release else "美工转派",
                "detail": json.dumps(detail, ensure_ascii=False, default=str),
            })
        group = subject["_group"]
        if group:
            status_sql = ", task_status = 'unassigned'" if release else ""
            conn.execute(text(f"UPDATE {GROUPS} SET designer = :designer{status_sql}, "
                              f"assigned_at = {'NULL' if release else 'CURRENT_TIMESTAMP'}, "
                              "updated_at = CURRENT_TIMESTAMP, updated_by = :operator WHERE id = :id"),
                         {"designer": designer, "operator": operator, "id": group["id"]})
    dashboard.clear_artwork_caches()
    return {"ok": True, "sku": subject["sku"], "groupId": subject["groupId"], "skus": subject["skus"],
            "operationId": operation_id,
            "previousDesigner": subject["designer"], "designer": designer,
            "status": "unassigned" if release else (subject["_group"] or subject["_tasks"][0])["task_status"],
            "reason": reason}


def dismiss_unassigned(engine, *, sku="", group_id=None, expected_token, operator, operator_uid, reason):
    """Cancel only pending demand, atomically for all members; preserve delivery evidence."""
    reason = str(reason or "").strip()
    if not reason:
        raise ArtworkAssignError("请填写移出分配栏的原因", 422)
    with engine.begin() as conn:
        subject = require_unassigned(conn, sku=sku, group_id=group_id)
        if subject["token"] != expected_token:
            raise ArtworkAssignError("任务已变化，请刷新后重新确认", 409)
        for task in subject["_tasks"]:
            done = task["task_status"] in {"done", "completed", "已完成", "已发送"}
            state = task["task_status"] if done else "not_required"
            conn.execute(text(f"UPDATE {TASKS} SET artwork_required=0, task_status=:state, "
                              "updated_at=CURRENT_TIMESTAMP WHERE sku=:sku"), {"state": state, "sku": task["sku"]})
            conn.execute(text(f"UPDATE {MASTER} SET artwork_required=0, "
                              "artwork_status=CASE WHEN artwork_status IN ('done','completed','已完成','已发送') "
                              "THEN artwork_status ELSE 'not_required' END, updated_at=CURRENT_TIMESTAMP WHERE sku=:sku"),
                         {"sku": task["sku"]})
            conn.execute(text(f"INSERT INTO {EVENTS} "
                              "(sku,event_type,source_key,actor,event_title,event_detail,occurred_at) "
                              "VALUES (:sku,'ARTWORK_TASK_REMOVED',:key,:actor,'运营不做，移出分配栏',:detail,CURRENT_TIMESTAMP)"),
                         {"sku": task["sku"], "key": f"artwork_dismiss:{uuid.uuid4().hex}", "actor": operator,
                          "detail": json.dumps({"reason": reason, "operator_uid": operator_uid,
                                                "group_id": subject["groupId"], "previous": task},
                                               ensure_ascii=False, default=str)})
        if subject["groupId"]:
            conn.execute(text(f"UPDATE {GROUPS} SET task_status='not_required', updated_by=:actor, "
                              "updated_at=CURRENT_TIMESTAMP WHERE id=:id"),
                         {"actor": operator, "id": subject["groupId"]})
    dashboard.clear_artwork_caches()
    return {"ok": True, "removed": subject["skus"], "groupId": subject["groupId"]}


def overlay_assignment_history(engine, items):
    """Show the latest applicable transfer on each visible card, including group cards."""
    skus = sorted({item.sku for item in items})
    if not skus:
        return
    with engine.connect() as conn:
        rows = _rows(conn, f"SELECT e.* FROM {EVENTS} e JOIN (SELECT sku,MAX(id) AS id FROM {EVENTS} "
                     "WHERE sku IN :skus AND event_type='ARTWORK_ASSIGN' GROUP BY sku) latest ON latest.id=e.id",
                     {"skus": skus}, expanding="skus")
    by_sku = {row["sku"]: row for row in rows}
    for item in items:
        row = by_sku.get(item.sku)
        if not row:
            continue
        detail = row.get("event_detail") or {}
        if isinstance(detail, str):
            try:
                detail = json.loads(detail)
            except (ValueError, TypeError):
                continue
        if not isinstance(detail, dict) or detail.get("source") != "artwork_dispatch":
            continue
        if detail.get("new_designer") != item.designer:
            continue
        item.reassignedBy = row.get("actor") or detail.get("operator")
        item.previousDesigner = detail.get("old_designer")
        item.reassignedAt = str(row.get("occurred_at") or "") or None
        item.reassignmentReason = detail.get("reason") or None
