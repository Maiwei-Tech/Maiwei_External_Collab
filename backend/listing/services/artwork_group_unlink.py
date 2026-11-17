"""Preview and unlink an unfinished association without cancelling its SKU tasks."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Callable
from uuid import uuid4

from sqlalchemy import bindparam, text

from listing.services import artwork_groups as ag


class UnlinkConflict(ValueError):
    pass


_HISTORY_REASON = "已有上传图片、完成套数或确认流水，不能直接取消关联；请由美工主管核对交付和绩效后处理"
_DONE = {"done", "completed", "已完成", "已发送"}


def _rows(conn, table, skus, *, lock=False):
    suffix = " FOR UPDATE" if lock and conn.dialect.name == "mysql" else ""
    return [dict(row) for row in conn.execute(text(
        f"SELECT * FROM {table} WHERE sku IN :skus ORDER BY sku, id{suffix}"
    ).bindparams(bindparam("skus", expanding=True)), {"skus": skus}).mappings()]


def _load(conn, group_id, *, lock=False):
    suffix = " FOR UPDATE" if lock and conn.dialect.name == "mysql" else ""
    
    
    group = conn.execute(text(
        f"SELECT * FROM listing_artwork_groups WHERE id=:id{suffix}"
    ), {"id": group_id}).mappings().first()
    if not group:
        raise LookupError(f"作图关联组 {group_id} 不存在")
    if group["status"] != "active":
        raise UnlinkConflict("该关联已取消或发生变化，请刷新页面")
    members = [dict(row) for row in conn.execute(text(
        "SELECT * FROM listing_artwork_group_members WHERE group_id=:id "
        f"ORDER BY sku, id{suffix}"
    ), {"id": group_id}).mappings()]
    skus = [row["sku"] for row in members]
    tasks = _rows(conn, "listing_artwork_tasks", skus, lock=lock)
    masters = _rows(conn, "listing_product_master", skus, lock=lock)
    images = _rows(conn, "listing_product_images", skus, lock=lock)
    credits = _rows(conn, "listing_artwork_revision_credits", skus, lock=lock)
    other_groups = list(conn.execute(text(
        "SELECT gm.group_id FROM listing_artwork_group_members gm "
        "JOIN listing_artwork_groups g ON g.id=gm.group_id "
        "WHERE gm.sku IN :skus AND g.status='active' AND g.id<>:id "
        f"ORDER BY g.id, gm.sku{suffix}"
    ).bindparams(bindparam("skus", expanding=True)), {"skus": skus, "id": group_id}).scalars())
    
    
    from listing.queries import _looks_image_bed
    parents = sorted({re.sub(r"-[0-9]+$", "", sku) for sku in skus
                      if re.search(r"-[0-9]+$", sku)} - set(skus))
    parent_rows = [*_rows(conn, "listing_artwork_tasks", parents, lock=lock),
                   *_rows(conn, "listing_product_master", parents, lock=lock)]
    known_parents = sorted({row["sku"] for row in parent_rows})
    inherited_images = [row for row in _rows(conn, "listing_product_images", known_parents, lock=lock)
                        if row.get("image_type") == "artwork"
                        and (row.get("status") or "success") == "success"
                        and _looks_image_bed(row.get("image_url") or "")]
    return {"group": dict(group), "members": members, "masters": masters,
            "tasks": tasks, "images": images, "credits": credits,
            "inheritedImages": inherited_images, "otherGroups": other_groups}


def _has_completion(row):
    if row.get("task_status", row.get("artwork_status")) in _DONE:
        return True
    if any(row.get(key) for key in ("completed_sets", "image_completed_sets", "credited_sets",
                                    "completed_at", "image_uploaded_at")):
        return True
    if row.get("audited_sets") is not None:
        return True
    source = row.get("source_json") or {}
    if isinstance(source, str):
        try:
            source = json.loads(source)
        except (ValueError, TypeError):
            
            return True
    return isinstance(source, dict) and any(
        key.startswith(("revision_base", "revision_physical_base")) for key in source)


def _preview(snapshot, reviews):
    group = snapshot["group"]
    tasks = {row["sku"]: row for row in snapshot["tasks"]}
    masters = {row["sku"]: row for row in snapshot["masters"]}
    skus = [row["sku"] for row in snapshot["members"]]
    reason = ""
    if snapshot["otherGroups"]:
        reason = "成员还存在其他有效关联，请先由美工主管核对重复关联"
    elif not skus or set(tasks) != set(skus) or set(masters) != set(skus):
        reason = "成员作图任务或产品数据不完整，暂不能取消关联"
    elif any(_has_manager_estimate(row) for row in tasks.values()):
        reason = "主管已预估该组套数，不能直接取消关联；请联系美工主管核对分配和套数"
    elif (_has_completion(group) or ag._decode_images(group.get("image_json"))
          or any(_has_completion(row) for row in [*tasks.values(), *masters.values()])
          or snapshot["credits"] or reviews or snapshot["inheritedImages"]
          or any(row.get("image_type") in {"artwork", "content"} for row in snapshot["images"])):
        reason = _HISTORY_REASON
    payload = {**snapshot, "reviews": reviews}
    token = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                     default=str, separators=(",", ":")).encode()).hexdigest()
    return {
        "groupId": group["id"], "groupType": group["group_type"], "skus": skus,
        "designer": group.get("designer") or "", "requiredSets": float(group["required_sets"]),
        "expectedToken": token, "canUnlink": not reason, "blockReason": reason,
        "members": [{"sku": sku, "productName": masters.get(sku, {}).get("product_name") or "",
                     "designer": tasks.get(sku, {}).get("designer") or "",
                     "requiredSets": float(tasks.get(sku, {}).get("required_sets") or 0),
                     "completedSets": float(tasks.get(sku, {}).get("completed_sets") or 0),
                     "taskStatus": tasks.get(sku, {}).get("task_status") or ""}
                    for sku in skus],
    }


def _has_manager_estimate(row):
    source = row.get("source_json") or {}
    if isinstance(source, str):
        try:
            source = json.loads(source)
        except (ValueError, TypeError):
            return True
    marker = source.get("artwork_estimate") if isinstance(source, dict) else None
    return isinstance(marker, dict) and bool(marker.get("version"))


def preview_unlink(engine, group_id, *, authorize: Callable, review_history: Callable):
    with engine.connect() as conn:
        snapshot = _load(conn, group_id)
        authorize(snapshot["group"], [row["sku"] for row in snapshot["members"]])
        reviews = review_history(group_id, [row["sku"] for row in snapshot["members"]])
        return _preview(snapshot, reviews)


def unlink_group(engine, group_id, *, expected_token, reason, operator, operator_uid,
                 authorize: Callable, review_history: Callable):
    reason = str(reason or "").strip()
    if not reason or len(reason) > 500:
        raise ValueError("请填写取消关联原因（1–500字）")
    if not isinstance(expected_token, str) or len(expected_token) != 64:
        raise ValueError("请先预览整组影响范围，再确认取消关联")
    with engine.begin() as conn:
        snapshot = _load(conn, group_id, lock=True)
        skus = [row["sku"] for row in snapshot["members"]]
        authorize(snapshot["group"], skus)
        preview = _preview(snapshot, review_history(group_id, skus))
        if preview["expectedToken"] != expected_token:
            raise UnlinkConflict("关联或任务已变化，请重新预览后确认")
        if not preview["canUnlink"]:
            raise UnlinkConflict(preview["blockReason"])
        ag._mark_group_deleted(conn, group_id, operator=operator)
        
        
        conn.execute(text("""
            INSERT INTO listing_product_events
                (sku, group_id, event_type, source_key, actor, actor_uid,
                 event_title, event_detail, occurred_at)
            VALUES ('', :gid, 'GROUP_DELETE', :key, :actor, :uid, :title,
                    :detail, CURRENT_TIMESTAMP)
        """), {"gid": group_id, "key": f"GROUP_DELETE:g{group_id}:{uuid4().hex}",
               "actor": operator, "uid": operator_uid, "title": f"取消作图关联 #{group_id}",
               "detail": json.dumps({"action": "unlink", "reason": reason, "before": preview,
                                     "skus": skus, "preservedSkuTasks": True}, ensure_ascii=False)})
    return {"ok": True, "groupId": group_id, "skus": skus, "status": "deleted"}
