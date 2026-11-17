"""Count correction snapshots. No images, requirements, approvals or DDL are written."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import bindparam, column, table, text


TABLES = {
    "tasks": ("listing_artwork_tasks", "sku"),
    "masters": ("listing_product_master", "sku"),
    "groups": ("listing_artwork_groups", "id"),
    "credits": ("listing_artwork_revision_credits", "id"),
}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     default=str, separators=(",", ":")).encode()).hexdigest()


def source(row):
    value = row.get("source_json") or {}
    return json.loads(value) if isinstance(value, str) else dict(value)


def snapshot(conn, sku, *, lock=False):
    suffix = " FOR UPDATE" if lock and conn.dialect.name == "mysql" else ""

    def read(sql, params):
        return [dict(row) for row in conn.execute(text(sql + suffix), params).mappings()]

    groups = read("""
        SELECT id, group_type, status, completed_sets, updated_by, updated_at
        FROM listing_artwork_groups WHERE status='active' AND id IN
          (SELECT group_id FROM listing_artwork_group_members WHERE sku=:sku)
        ORDER BY id
    """, {"sku": sku})
    members = []
    for group in groups:
        members.extend(read("SELECT group_id, sku FROM listing_artwork_group_members "
                            "WHERE group_id=:id ORDER BY sku", {"id": group["id"]}))
    skus = sorted({sku, *(r["sku"] for r in members)})
    params = {"s" + str(i): value for i, value in enumerate(skus)}
    placeholders = ",".join(":" + key for key in params)
    masters = read("SELECT sku, image_completed_sets, updated_at FROM listing_product_master "
                   f"WHERE sku IN ({placeholders}) ORDER BY sku", params)
    tasks = read("SELECT sku, designer, task_status, completed_sets, credited_sets, audited_sets, "
                 "source_json, image_uploaded_at, completed_at, updated_at "
                 f"FROM listing_artwork_tasks WHERE sku IN ({placeholders}) ORDER BY sku", params)
    credits = read("SELECT id, sku, designer, sets, credited_at, note FROM listing_artwork_revision_credits "
                   "WHERE sku=:sku ORDER BY id", {"sku": sku})
    return dict(tasks=tasks, masters=masters, groups=groups, members=members, credits=credits)


def validate(snap, sku, rows):
    task = next((r for r in snap["tasks"] if r["sku"] == sku), None)
    master = next((r for r in snap["masters"] if r["sku"] == sku), None)
    if not task or not master or task["task_status"] != "done":
        raise ValueError("仅可纠正已交图任务的报数；请先结束正在进行的作图任务")
    if task["audited_sets"] is not None:
        raise ValueError("该 SKU 已人工核定，须由负责人核对核定记录")
    if (task["designer"] or "").strip() != (rows[0].designer_name or "").strip():
        raise ValueError("任务美工已变更，不能替原美工修改报数")
    if any(g["group_type"] != "variant" for g in snap["groups"]):
        raise ValueError("整组共用图或组合任务须按整组核对，不能单独修改成员报数")
    total = sum(r.accounting_sets for r in rows)
    if Decimal(str(task["completed_sets"])) != total or Decimal(str(master["image_completed_sets"])) != total:
        raise ValueError("完成套数与确认流水不一致，可能正在上传；请刷新后核对")
    credits = [r for r in snap["credits"] if Decimal(str(r["sets"])) != 0]
    if Decimal(str(task["credited_sets"] or 0)) != total - rows[0].accounting_sets:
        raise ValueError("改图计套与报数流水不一致，请负责人核对")
    if len(credits) != len(rows) - 1:
        raise ValueError("存在无法对应的改图绩效，不能合并纠错")
    for credit, review in zip(credits, rows[1:]):
        credited_at = credit["credited_at"]
        if isinstance(credited_at, str):
            credited_at = datetime.fromisoformat(credited_at)
        if (Decimal(str(credit["sets"])) != review.accounting_sets
                or credit["designer"] != review.designer_name
                or abs((credited_at - review.accounting_at).total_seconds()) >= 1):
            raise ValueError("改图绩效的人员、套数或作图日期不匹配，不能合并纠错")
    return task


def validate_increment(snap, sku, row):
    """Match one append report to its credit; never infer or rewrite a historical base."""
    task = next((r for r in snap["tasks"] if r["sku"] == sku), None)
    master = next((r for r in snap["masters"] if r["sku"] == sku), None)
    if not task or not master or task["task_status"] != "done":
        raise ValueError("仅可纠正已交图任务的报数，请先结束正在进行的作图任务")
    if task["designer"] != row.designer_name:
        raise ValueError("任务美工已变更，不能替原美工修改报数")
    if any(g["group_type"] != "variant" for g in snap["groups"]):
        raise ValueError("整组共用图或组合任务须按整组核对，不能单独修改成员报数")
    if (Decimal(str(task["completed_sets"])) != row.claimed_sets
            or Decimal(str(master["image_completed_sets"])) != row.claimed_sets):
        raise ValueError("完成套数与本笔累计不一致，请刷新后核对")
    credited = Decimal(str(task["credited_sets"] or 0))
    if not row.accounting_sets <= credited <= row.claimed_sets:
        raise ValueError("追加计套与报数不一致，请负责人核对")
    matches = []
    for credit in snap["credits"]:
        at = credit["credited_at"]
        if isinstance(at, str):
            at = datetime.fromisoformat(at)
        if (Decimal(str(credit["sets"])) == row.accounting_sets
                and credit["designer"] == row.designer_name
                and abs((at - row.accounting_at).total_seconds()) < 1):
            matches.append(credit)
    if len(matches) != 1:
        raise ValueError("未找到唯一对应的追加计套记录，请负责人核对")
    return task, matches[0]


def _contributions(conn, skus):
    from listing.services.artwork_dashboard import _artwork_set_contribution_sql
    query = text(f"SELECT t.sku, {_artwork_set_contribution_sql()} AS sets "
                 "FROM listing_artwork_tasks t LEFT JOIN listing_product_master m ON m.sku=t.sku "
                 "WHERE t.sku IN :skus").bindparams(bindparam("skus", expanding=True))
    return {r.sku: float(r.sets or 0) for r in conn.execute(query, {"skus": skus})}


def _write(conn, name, row, changes):
    name, key = TABLES[name]
    target = table(name, *[column(k) for k in {key, *changes}])
    values = {k: float(v) if isinstance(v, Decimal) else v for k, v in changes.items()}
    conn.execute(target.update().where(target.c[key] == row[key]).values(**values))


def _event(conn, sku, actor, detail, kind="ARTWORK_REPORT_CORRECTION"):
    conn.execute(text("""
        INSERT INTO listing_product_events
          (sku, event_type, source_key, actor, event_title, event_detail, occurred_at)
        VALUES (:sku, :kind, :key, :actor, :title, :detail, CURRENT_TIMESTAMP)
    """), dict(sku=sku, kind=kind, key=kind + ":" + uuid4().hex, actor=actor,
               title="作图报数纠错" if kind == "ARTWORK_REPORT_CORRECTION" else "回滚作图报数纠错",
               detail=json.dumps(detail, ensure_ascii=False, default=str)))


def apply(engine, *, sku, rows, sets, expected, actor, reason, key, replacement_id, increment=False):
    with engine.begin() as conn:
        before = snapshot(conn, sku, lock=True)
        if digest(before) != expected:
            raise ValueError("作图记录已变化，请刷新纠错明细后重新提交")
        if increment:
            task, credit = validate_increment(before, sku, rows[0])
        else:
            task = validate(before, sku, rows)
        peers = [r for r in before["tasks"] if r["sku"] != sku and r["audited_sets"] is None
                 and "revision_base_sets" not in source(r) and (r["image_uploaded_at"] or r["completed_at"])]
        freeze = peers + ([task] if increment and task["audited_sets"] is None
                          and "revision_base_sets" not in source(task) else [])
        contributions = _contributions(conn, [r["sku"] for r in freeze]) if freeze else {}
        for peer in peers:
            data = source(peer)
            data["revision_base_sets"] = contributions[peer["sku"]]
            _write(conn, "tasks", peer, {"source_json": json.dumps(data, ensure_ascii=False)})
        data = source(task)
        data["report_correction_key"] = key
        if increment:
            total = rows[0].claimed_sets - rows[0].accounting_sets + sets
            credited = Decimal(str(task["credited_sets"])) - rows[0].accounting_sets + sets
            if sku in contributions:
                data["revision_base_sets"] = contributions[sku]
        else:
            total, credited = sets, 0
            from listing.services.artwork_workload import performance_sets, workload_from_source
            data["revision_base_sets"] = performance_sets(sets, workload_from_source(data))
            if "revision_physical_base_sets" in data:
                data["revision_physical_base_sets"] = float(sets)
        now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
        _write(conn, "tasks", task, dict(completed_sets=total, credited_sets=credited,
               source_json=json.dumps(data, ensure_ascii=False), updated_at=now))
        master = next(r for r in before["masters"] if r["sku"] == sku)
        _write(conn, "masters", master, dict(image_completed_sets=total, updated_at=now))
        if increment:
            _write(conn, "credits", credit, {"sets": sets})
        else:
            for credit in before["credits"]:
                if credit["sets"]:
                    _write(conn, "credits", credit, {"sets": 0})
        for group in before["groups"]:
            member_skus = {r["sku"] for r in before["members"] if r["group_id"] == group["id"]}
            group_total = sum(total if r["sku"] == sku else Decimal(str(r["completed_sets"] or 0))
                              for r in before["tasks"] if r["sku"] in member_skus)
            _write(conn, "groups", group, dict(completed_sets=group_total, updated_by=actor, updated_at=now))
        after = snapshot(conn, sku, lock=True)
        detail = dict(key=key, reason=reason, reviewIds=[r.id for r in rows],
                      replacementId=replacement_id, sets=str(sets),
                      scope="increment" if increment else "initial", before=before, after=after)
        _event(conn, sku, actor, detail)
        return detail


def restore(engine, *, sku, actor, change):
    with engine.begin() as conn:
        current = snapshot(conn, sku, lock=True)
        if digest(current) != digest(change["after"]):
            raise RuntimeError("纠错回滚遇到并发修改，需负责人核对；未覆盖后来的记录")
        for name, (_, key) in TABLES.items():
            for row in change["before"][name]:
                _write(conn, name, row, {k: v for k, v in row.items() if k != key})
        _event(conn, sku, actor, dict(key=change["key"], reason="确认记录保存失败，恢复纠错前套数"),
               kind="ARTWORK_REPORT_CORRECTION_ROLLBACK")
