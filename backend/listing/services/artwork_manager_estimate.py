"""主管维护唯一作图预估；交图、确认记录仅保存该值的系统快照。"""
from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from sqlalchemy import bindparam, column, inspect, or_, table, text

from listing.constants import biz_line_of
from listing.services.artwork_correction_counts import digest
from listing.services.artwork_workload import performance_sets, workload_from_source
from listing.sets_review_models import ArtworkSetsReview as Review


TABLES = {
    "tasks": ("listing_artwork_tasks", "sku"),
    "masters": ("listing_product_master", "sku"),
    "groups": ("listing_artwork_groups", "id"),
    "credits": ("listing_artwork_revision_credits", "id"),
}
SHARED_TYPES = {"combo", "variant_shared"}
GROUP_TYPES = SHARED_TYPES | {"variant"}


def _now():
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def _number(value, *, allow_zero=False):
    try:
        number = Decimal(str(value))
        if (not isinstance(value, bool) and number.is_finite()
                and (0 if allow_zero else Decimal("0.25")) <= number <= 99
                and number * 4 == int(number * 4)):
            return number
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        pass
    raise ValueError(f"预估套数须为 {'0' if allow_zero else '0.25'}~99，且为 0.25 的倍数")


def _source(row):
    raw = row.get("source_json") or {}
    return json.loads(raw) if isinstance(raw, str) else dict(raw)


def _rows(conn, sql, params=None, *, many=None, lock=False):
    if lock and conn.dialect.name != "sqlite":
        sql += " FOR UPDATE"
    statement = text(sql)
    if many:
        statement = statement.bindparams(bindparam(many, expanding=True))
    return [dict(row) for row in conn.execute(statement, params or {}).mappings()]


def _snapshot(conn, *, sku="", group_id=None, lock=False):
    sku = str(sku or "").strip()
    if bool(sku) == bool(group_id):
        raise ValueError("请提供一个 SKU 或一个关联组")
    if sku:
        groups = _rows(conn, "SELECT g.* FROM listing_artwork_groups g "
                       "JOIN listing_artwork_group_members gm ON gm.group_id=g.id "
                       "WHERE gm.sku=:sku AND g.status='active' ORDER BY g.id",
                       {"sku": sku}, lock=lock)
    else:
        groups = _rows(conn, "SELECT * FROM listing_artwork_groups "
                       "WHERE id=:id AND status='active'", {"id": group_id}, lock=lock)
        if not groups:
            raise ValueError("作图关联组不存在或已移除")
    if len(groups) > 1:
        raise ValueError("SKU 属于多个作图组，请先核对关联关系")
    group_id = groups[0]["id"] if groups else None
    members = (_rows(conn, "SELECT * FROM listing_artwork_group_members "
                     "WHERE group_id=:id ORDER BY sku", {"id": group_id}, lock=lock)
               if group_id else [])
    skus = sorted({row["sku"] for row in members}) if group_id else [sku]
    if not skus:
        raise ValueError("关联组没有成员")
    tasks = _rows(conn, "SELECT * FROM listing_artwork_tasks WHERE sku IN :skus ORDER BY sku",
                  {"skus": skus}, many="skus", lock=lock)
    masters = _rows(conn, "SELECT * FROM listing_product_master WHERE sku IN :skus ORDER BY sku",
                    {"skus": skus}, many="skus", lock=lock)
    if len(tasks) != len(skus) or len(masters) != len(skus):
        raise ValueError("作图任务或产品资料不完整，请先核对")
    actual = _rows(conn, "SELECT gm.sku,gm.group_id FROM listing_artwork_group_members gm "
                   "JOIN listing_artwork_groups g ON g.id=gm.group_id "
                   "WHERE gm.sku IN :skus AND g.status='active' ORDER BY gm.sku,gm.group_id",
                   {"skus": skus}, many="skus", lock=lock)
    expected = [{"sku": s, "group_id": group_id} for s in skus] if group_id else []
    if actual != expected:
        raise ValueError("作图关联关系已变化，请刷新后重试")
    credits = []
    if inspect(conn).has_table(TABLES["credits"][0]):
        credits = _rows(conn, "SELECT * FROM listing_artwork_revision_credits "
                        "WHERE sku IN :skus ORDER BY id", {"skus": skus}, many="skus", lock=lock)
    images = _rows(conn, "SELECT sku,image_type,image_url FROM listing_product_images WHERE sku IN :skus "
                   "AND image_type IN ('artwork','content') ORDER BY sku,image_url",
                   {"skus": skus}, many="skus", lock=lock)
    return dict(sku=sku or skus[0], groupId=group_id, skus=skus, members=members,
                tasks=tasks, masters=masters, groups=groups, credits=credits, images=images)


def _write(conn, name, row, changes):
    name, key = TABLES[name]
    changes = {k: v for k, v in changes.items() if k in row}
    target = table(name, *[column(k) for k in {key, *changes}])
    values = {k: float(v) if isinstance(v, Decimal) else v for k, v in changes.items()}
    conn.execute(target.update().where(target.c[key] == row[key]).values(**values))


def _event(conn, snap, *, key, operator, operator_uid, detail, rollback=False):
    conn.execute(text("""
        INSERT INTO listing_product_events
          (sku,event_type,source_key,actor,event_title,event_detail,occurred_at)
        VALUES (:sku,:kind,:key,:actor,:title,:detail,:at)
    """), dict(sku=snap["sku"], kind="ARTWORK_ESTIMATE_ROLLBACK" if rollback else "ARTWORK_ESTIMATE",
               key=key, actor=operator, title="恢复主管预估" if rollback else "主管设置作图预估",
               detail=json.dumps(dict(operatorUid=operator_uid, **detail), ensure_ascii=False, default=str),
               at=_now()))


def _demands(snap, sets, member_sets):
    total = _number(sets)
    group = snap["groups"][0] if snap["groups"] else None
    if group and group["group_type"] == "variant":
        if not isinstance(member_sets, dict) or set(member_sets) != set(snap["skus"]):
            raise ValueError("逐款变体须填写全部成员的预估套数")
        demands = {sku: _number(member_sets[sku], allow_zero=True) for sku in snap["skus"]}
        if sum(demands.values()) != total:
            raise ValueError("各成员预估套数之和必须等于整组预估套数")
    else:
        if member_sets:
            raise ValueError("单品或共用图任务只填写一个预估套数")
        demands = {sku: total for sku in snap["skus"]}
    return total, demands


def _set_required(conn, snap, total, demands, *, operator, operator_uid, version):
    now = _now()
    for task in snap["tasks"]:
        source = _source(task)
        source["artwork_estimate"] = dict(version=version, pending=False, operator=operator,
                                          operatorUid=operator_uid, estimatedAt=now.isoformat())
        _write(conn, "tasks", task, dict(required_sets=demands[task["sku"]],
               source_json=json.dumps(source, ensure_ascii=False), updated_at=now))
    for master in snap["masters"]:
        _write(conn, "masters", master, dict(artwork_required_sets=demands[master["sku"]], updated_at=now))
    for group in snap["groups"]:
        _write(conn, "groups", group, dict(required_sets=total, updated_by=operator, updated_at=now))


def set_assignment_estimate(conn, *, sku="", group_id=None, sets, member_sets=None,
                            operator, operator_uid=None):
    """由已鉴权的分配事务调用；不提交事务，不修改交图/确认/历史产出。"""
    before = _snapshot(conn, sku=sku, group_id=group_id, lock=True)
    total, demands = _demands(before, sets, member_sets)
    version = uuid4().hex
    _set_required(conn, before, total, demands, operator=operator,
                  operator_uid=operator_uid, version=version)
    after = _snapshot(conn, sku=sku, group_id=group_id, lock=True)
    _event(conn, before, key="artwork-estimate:" + version, operator=operator,
           operator_uid=operator_uid, detail=dict(reason="分配时预估", before=before, after=after))
    return dict(sets=float(total), memberSets={k: float(v) for k, v in demands.items()},
                version=version, skus=before["skus"], groupId=before["groupId"])


def _reviews(db, snap, *, lock=False):
    query = db.query(Review).filter(or_(Review.sku.in_(snap["skus"]),
                                      Review.group_id == snap["groupId"] if snap["groupId"] else False))
    query = query.order_by(Review.id).populate_existing()
    if lock:
        query = query.with_for_update()
    return query.all()


def _active(rows):
    return [row for row in rows if row.status not in ("superseded", "cancelled", "expired")]


def _day(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.date() if value else None


def _copied_group_upload_baseline(snap, rows):
    """Recognize a no-increment repeat that copied one shared delivery onto zero-share sizes."""
    group = snap["groups"][0]
    active = _active(rows)
    total = group.get("completed_sets")
    if (group["group_type"] != "variant" or group.get("task_status") != "done"
            or not total or total != group.get("required_sets") or len(active) != 1 or len(rows) < 2):
        return False
    baseline_keys = {"revision_base_sets", "revision_physical_base_sets"}
    if any({k for k in _source(t) if k.startswith(("revision_base", "revision_physical_base"))}
           != baseline_keys for t in snap["tasks"]):
        return False
    owner = active[0]
    positive = [t for t in snap["tasks"] if t.get("required_sets") == total]
    if (len(positive) != 1 or owner.sku != positive[0]["sku"]
            or any(t.get("required_sets") != 0 for t in snap["tasks"] if t != positive[0])
            or any(i["sku"] != owner.sku for i in snap["images"])):
        return False
    day = _day(group.get("completed_at"))
    revision = (owner.workload_snapshot or {}).get("revision") or {}
    if (day is None or revision.get("groupId") != group["id"] or revision.get("groupType") != "variant"
            or set(revision.get("memberSkus") or []) != set(snap["skus"])
            or _day(revision.get("firstCompletedAt")) != day or _day(revision.get("uploadedAt")) != day
            or revision.get("designer") != group.get("designer")):
        return False
    if any(r.group_id != group["id"] or r.sku != owner.sku
           or r.status not in {"superseded", owner.status} or r.designer_name != group.get("designer")
           or r.claimed_sets != total or r.accounting_sets != total or r.required_sets != total
           or _day(r.accounting_at) != day
           or (r.workload_snapshot or {}).get("quantityOwner") != "artwork_manager"
           or (r.workload_snapshot or {}).get("deliveryReady") is not True for r in rows):
        return False
    versions = set()
    for task in snap["tasks"]:
        source = _source(task)
        estimate = source.get("artwork_estimate") or {}
        master = next(m for m in snap["masters"] if m["sku"] == task["sku"])
        weighted = performance_sets(total, workload_from_source(source))
        if (estimate.get("pending") is not False or not estimate.get("version")
                or source["revision_base_sets"] != weighted or source["revision_physical_base_sets"] != total
                or task.get("completed_sets") is not None or master.get("image_completed_sets") is not None
                or master.get("artwork_required_sets") != task.get("required_sets")
                or any(Decimal(str((r.workload_snapshot or {}).get("factor", 1)))
                       != Decimal(str((workload_from_source(source) or {}).get("factor", 1))) for r in rows)):
            return False
        versions.add(estimate["version"])
    return len(versions) == 1


def _target_snapshot(snap, rows, group_type):
    """Change only an existing association; do not reinterpret ambiguous history."""
    if group_type is None:
        return snap
    if group_type not in GROUP_TYPES:
        raise ValueError("关联类型须为 combo、variant 或 variant_shared")
    if not snap["groups"]:
        raise ValueError("只有既有作图关联组可以修改关联类型")
    group = snap["groups"][0]
    if group_type == group["group_type"]:
        return snap
    if len({biz_line_of(sku) for sku in snap["skus"]}) != 1:
        raise ValueError("跨业务线关联组须先核对，不能直接更改关联类型")
    target = deepcopy(snap)
    target["groups"][0]["group_type"] = group_type
    target["typeChanged"] = True
    historical = bool(rows or snap["images"] or snap["credits"] or group.get("completed_at")
                      or group.get("completed_sets") or group.get("image_json")
                      or group.get("task_status") in {"done", "completed", "已完成", "已发送"})
    historical = historical or any(
        t.get("image_uploaded_at") or t.get("completed_at") or t.get("completed_sets")
        or t.get("credited_sets") or t.get("audited_sets") is not None
        or t.get("task_status") in {"done", "completed", "已完成", "已发送"}
        or any(k.startswith(("revision_base", "revision_physical_base")) for k in _source(t))
        for t in snap["tasks"])
    historical = historical or any(
        m.get("image_completed_sets") or m.get("image_uploaded_at")
        or m.get("artwork_status") in {"done", "completed", "已完成", "已发送"}
        for m in snap["masters"])
    if not historical:
        return target
    if group_type in SHARED_TYPES and group["group_type"] in SHARED_TYPES:
        return target  
    error = "该组存在不同交付日期、美工、审核结论或复杂历史计套，不能直接更改关联类型；请先核对历史交付和核定记录"
    if any(t.get("audited_sets") is not None or t.get("credited_sets") for t in snap["tasks"]):
        raise ValueError(error)
    if any(c.get("sets") for c in snap["credits"]):
        raise ValueError(error)
    reconciled = _copied_group_upload_baseline(snap, rows)
    for task in snap["tasks"]:
        source = _source(task)
        if (any(k.startswith(("revision_base", "revision_physical_base")) for k in source)
                and not reconciled
                and not ((source.get("artwork_group_correction") or {}).get("baselineOwned") is True
                         and source["artwork_group_correction"].get("groupId") == snap["groupId"])):
            raise ValueError(error)
    designers = {str(t.get("designer") or "").strip() for t in snap["tasks"]}
    days = {_day(t.get("image_uploaded_at") or t.get("completed_at")) for t in snap["tasks"]}
    if len(designers) != 1 or "" in designers or len(days) != 1 or None in days:
        raise ValueError(error)
    if group.get("designer") and str(group["designer"]).strip() not in designers:
        raise ValueError(error)
    if group.get("completed_at") and _day(group["completed_at"]) not in days:
        raise ValueError(error)
    active = _active(rows)
    grouped = [r for r in active if r.group_id is not None]
    if (not active or any(r.status not in {"pending", "approved", "rejected", "completed"} for r in active)
            or len({r.status for r in active}) != 1
            or len({r.designer_uid for r in active if r.designer_uid is not None}) > 1
            or any(r.accounting_sets is None or r.accounting_sets < 0
                   or r.claimed_sets != r.accounting_sets or r.designer_name not in designers
                   or _day(r.accounting_at) not in days for r in active)):
        raise ValueError(error)
    if grouped:
        if (len(active) != 1 or grouped[0].group_id != snap["groupId"]
                or grouped[0].sku not in snap["skus"]):
            raise ValueError(error)
    elif len(active) != len(snap["skus"]) or {r.sku for r in active} != set(snap["skus"]):
        raise ValueError(error)
    factors = {Decimal(str((workload_from_source(_source(t)) or {}).get("factor", 1)))
               for t in snap["tasks"]}
    factors.update(Decimal(str((r.workload_snapshot or {}).get("factor", 1))) for r in active)
    if len(factors) != 1 or not all(f.is_finite() and f > 0 for f in factors):
        raise ValueError(error)
    target["simpleTypeChange"] = True
    if reconciled:
        target["reconciledGroupBaseline"] = True
    return target


def _token(rows, snap):
    return digest(dict(business=snap, reviews=[{c.name: getattr(r, c.name)
                                               for c in Review.__table__.columns} for r in rows]))


def context(db, engine, *, sku="", group_id=None):
    with engine.connect() as conn:
        snap = _snapshot(conn, sku=sku, group_id=group_id)
    rows = _reviews(db, snap)
    group = snap["groups"][0] if snap["groups"] else None
    total = group.get("required_sets") if group else snap["tasks"][0].get("required_sets")
    subject = dict(sku=snap["sku"], groupId=snap["groupId"],
                   groupType=group["group_type"] if group else None, skus=snap["skus"])
    return dict(subject=subject, **subject,
                sets=float(total) if total is not None else None,
                memberSets={r["sku"]: float(r["required_sets"]) if r.get("required_sets") is not None else None
                            for r in snap["tasks"]}, token=_token(rows, snap),
                rows=[dict(id=r.id, sku=r.sku, status=r.status, recipientName=r.recipient_name,
                           sets=float(r.accounting_sets if r.accounting_sets is not None else r.claimed_sets),
                           accountingAt=r.accounting_at.isoformat() if r.accounting_at else None)
                      for r in _active(rows)])


def _review_plan(rows, total, demands, snap):
    """旧多笔只调整最后一笔有数量的快照，绝不把差额摊进更早月份。"""
    active = _active(rows)
    for row in active:
        snapshot = row.workload_snapshot or {}
        if (snapshot.get("quantityOwner") == "artwork_manager"
                and snapshot.get("deliveryReady") is False):
            raise ValueError("图片正在提交，请稍后刷新")
    grouped = [r for r in active if r.group_id is not None]
    if grouped and any(r.group_id is None for r in active):
        raise ValueError("存在整组及成员的混合历史计套，请先核对，不能覆盖历史分摊")
    group = snap["groups"][0] if snap["groups"] else None
    review_demands = demands
    if group and group["group_type"] in SHARED_TYPES and not grouped:
        owners = {r.sku for r in active if
                  (r.accounting_sets if r.accounting_sets is not None else r.claimed_sets) > 0}
        if len(owners) > 1 and not snap.get("simpleTypeChange"):
            raise ValueError("共用图组存在多成员独立历史计套，请先核对，不能按整组覆盖")
        if active:
            
            
            owner = (next(iter(owners)) if len(owners) == 1 and not snap.get("simpleTypeChange") else
                     min((m for m in snap["members"] if any(r.sku == m["sku"] for r in active)),
                         key=lambda m: (m.get("sort_order") or 0, m["sku"]))["sku"])
            review_demands = {sku: total if sku == owner else Decimal(0) for sku in demands}
    scopes = [(grouped, total)] if grouped else [([r for r in active if r.sku == sku], value)
                                                for sku, value in review_demands.items()]
    plans = []
    for selected, target in scopes:
        if not selected:
            continue
        
        
        chosen = next((r for r in reversed(selected)
                       if (r.accounting_sets if r.accounting_sets is not None else r.claimed_sets) > 0), selected[-1])
        older = [r for r in selected if r.id < chosen.id and r.accounting_sets is not None]
        retained = sum((r.accounting_sets for r in older), Decimal(0))
        if chosen.accounting_sets is None and any(r.accounting_sets is not None for r in selected):
            raise ValueError("存在新旧混合计套快照，请先核对历史记录")
        amount = target - retained
        if amount < 0:
            raise ValueError(f"预估不能低于已保留的历史累计 {retained:g} 套；请先核对历史多笔计套")
        old_amount = chosen.accounting_sets if chosen.accounting_sets is not None else chosen.claimed_sets
        if old_amount == 0 and amount > 0:
            task = next(t for t in snap["tasks"] if t["sku"] == chosen.sku)
            master = next(m for m in snap["masters"] if m["sku"] == chosen.sku)
            first_day = _day(task.get("image_uploaded_at") or master.get("image_uploaded_at")
                             or task.get("completed_at") or (group or {}).get("completed_at"))
            if first_day is None or _day(chosen.accounting_at) != first_day:
                raise ValueError("零套记录的确认日期与原交付日期不一致，不能直接增加套数；请先核对历史交付和核定记录")
        if (old_amount != amount or chosen.required_sets != target or chosen.claimed_sets != target
                or snap.get("typeChanged")):
            plans.append((chosen, amount, target))
        for repeat in selected:
            if (repeat.id > chosen.id and repeat.accounting_sets == 0
                    and (repeat.required_sets != target or repeat.claimed_sets != target)):
                plans.append((repeat, Decimal(0), target))
    return plans


def _replace_type_reviews(db, rows, snap, total, demands, *, key):
    """Migrate only proven simple history to the next upload's native scope.

    Originals remain superseded with their exact decision/recipient evidence;
    the replacement retains that conclusion instead of requiring a new approval.
    """
    active = _active(rows)
    source_data = {row.id: {c.name: getattr(row, c.name) for c in Review.__table__.columns
                           if c.name not in {"id", "submission_key", "message_id", "updated_at"}}
                   for row in active}
    group = snap["groups"][0]
    shared = group["group_type"] in SHARED_TYPES
    by_sku = {row.sku: row for row in active}
    if shared:
        representative = min(snap["members"], key=lambda m: (m.get("sort_order") or 0, m["sku"]))["sku"]
        specs = [(by_sku.get(representative, active[0]), representative, total, group["id"])]
    else:
        specs = [(by_sku.get(sku, active[0]), sku, demands[sku], None) for sku in snap["skus"]]
    replacements = []
    for source, sku, amount, group_id in specs:
        data = dict(source_data[source.id])
        snapshot = {**(data.get("workload_snapshot") or {}), "groupCorrection": {
            "version": key, "groupId": group["id"], "groupType": group["group_type"],
            "sourceReviewIds": [r.id for r in active] if shared else [source.id],
        }}
        data.update(sku=sku, group_id=group_id, claimed_sets=amount, required_sets=amount,
                    accounting_sets=amount, final_sets=amount if source.status == "approved" else source.final_sets,
                    workload_snapshot=snapshot, submission_key=digest([key, source.id, sku, group_id]))
        if sku != source.sku:
            data["product_name"] = next(m for m in snap["masters"] if m["sku"] == sku).get("product_name") or ""
        replacement = Review(**data)
        db.add(replacement)
        replacements.append(replacement)
    
    for row in active:
        row.status = "superseded"
    db.flush()
    return replacements


def _replace_reviews(db, plans, *, key):
    replacements = []
    for row, amount, total in plans:
        data = {c.name: getattr(row, c.name) for c in Review.__table__.columns
                if c.name not in {"id", "submission_key", "message_id", "updated_at"}}
        data.update(claimed_sets=total, required_sets=total,
                    accounting_sets=amount if row.accounting_sets is not None else None,
                    final_sets=amount if row.status == "approved" else row.final_sets,
                    submission_key=digest([key, row.id]))
        replacement = Review(**data)
        db.add(replacement)
        row.status = "superseded"
        db.flush()
        replacements.append(replacement)
    return replacements


def _mirror_completed(conn, snap, total, demands, plans):
    """只更新已经交图的数量镜像；既有日期、图片、状态均保留。"""
    group = snap["groups"][0] if snap["groups"] else None
    shared = group is not None and group["group_type"] in ("combo", "variant_shared")
    group_delivered = bool(group and (group.get("completed_at") or group.get("image_json")
                                     or group.get("task_status") == "done"))
    if shared:
        owners = {str(t.get("designer") or "").strip() for t in snap["tasks"]}
        owners.discard("")
        if len(owners) > 1:
            raise ValueError("共用图组存在不同美工的历史交付，请先核对，不能改写归属")
    representative = min(snap["members"], key=lambda r: (r.get("sort_order") or 0, r["sku"]))["sku"] if shared else None
    if shared and (any(t["sku"] != representative and t.get("credited_sets") for t in snap["tasks"])
                   or any(c["sku"] != representative and c.get("sets") for c in snap["credits"])):
        raise ValueError("共用图组存在跨成员历史修图计套，请先核对历史分摊后修改")
    credit_changes = {}
    for row, amount, _ in plans:
        if row.accounting_sets is None:
            continue
        matches = []
        for credit in snap["credits"]:
            at = credit.get("credited_at")
            if isinstance(at, str):
                at = datetime.fromisoformat(at)
            if (credit["sku"] == row.sku and credit.get("designer") == row.designer_name
                    and row.accounting_at is not None and at is not None
                    and abs((at - row.accounting_at).total_seconds()) < 1
                    and Decimal(str(credit["sets"])) == row.accounting_sets):
                matches.append(credit)
        if len(matches) > 1:
            raise ValueError("历史修图流水无法唯一对应，请先核对")
        if matches:
            credit = matches[0]
            credit_changes[row.sku] = credit_changes.get(row.sku, Decimal(0)) + amount - row.accounting_sets
            _write(conn, "credits", credit, {"sets": amount})
        elif row.claimed_sets > row.accounting_sets and amount != row.accounting_sets:
            raise ValueError("最后一笔增量无法对应历史修图流水，请先核对")
    for task in snap["tasks"]:
        sku = task["sku"]
        delivered = bool(task.get("image_uploaded_at") or task.get("completed_at")
                         or task.get("task_status") == "done" or group_delivered)
        if not delivered:
            continue
        
        
        target = demands[sku]
        if task.get("audited_sets") is not None:
            raise ValueError("该任务已有独立人工绩效核定，请先核对核定记录后修改")
        if (shared and task.get("completed_sets") is None and "revision_base_sets" not in _source(task)
                and not snap.get("typeChanged")):
            continue
        credited = Decimal(str(task.get("credited_sets") or 0)) + credit_changes.get(sku, Decimal(0))
        if credited < 0 or credited > target:
            raise ValueError("预估低于历史修图已转出套数，请先核对历史多笔计套")
        source = _source(task)
        
        latest = _rows(conn, "SELECT source_json FROM listing_artwork_tasks WHERE sku=:sku", {"sku": sku})[0]
        source["artwork_estimate"] = _source(latest)["artwork_estimate"]
        if snap.get("typeChanged"):
            marker = source.get("artwork_group_correction") or {}
            owned = (not any(k.startswith(("revision_base", "revision_physical_base")) for k in source)
                     or snap.get("reconciledGroupBaseline") is True
                     or (marker.get("baselineOwned") is True and marker.get("groupId") == group["id"]))
            source["artwork_group_correction"] = dict(version=source["artwork_estimate"]["version"],
                                                      groupId=group["id"], groupType=group["group_type"],
                                                      baselineOwned=owned)
        if shared:
            source["revision_base_sets"] = (performance_sets(target - credited, workload_from_source(source))
                                            if sku == representative else 0)
        elif "revision_base_sets" in source or snap.get("typeChanged"):
            source["revision_base_sets"] = performance_sets(target - credited, workload_from_source(source))
        if "revision_physical_base_sets" in source:
            source["revision_physical_base_sets"] = float(target - credited)
        preserve_null = (shared and task.get("completed_sets") is None
                         and (snap.get("typeChanged") or (source.get("artwork_group_correction") or {}).get("baselineOwned")))
        completed = None if preserve_null else target
        _write(conn, "tasks", task, dict(completed_sets=completed, credited_sets=credited,
               source_json=json.dumps(source, ensure_ascii=False)))
        master = next(r for r in snap["masters"] if r["sku"] == sku)
        _write(conn, "masters", master, {
            "image_completed_sets": None if preserve_null and master.get("image_completed_sets") is None else target})
    if group and (group_delivered or any(t.get("image_uploaded_at") or t.get("completed_at")
                                       or t.get("task_status") == "done" for t in snap["tasks"])):
        value = total if shared else sum(Decimal(str(demands[t["sku"]])) for t in snap["tasks"]
                                        if t.get("image_uploaded_at") or t.get("completed_at")
                                        or t.get("task_status") == "done")
        _write(conn, "groups", group, {"completed_sets": value})


def _restore(engine, change, *, operator, operator_uid):
    before, after = change["before"], change["after"]
    subject = dict(group_id=before["groupId"]) if before["groupId"] else dict(sku=before["sku"])
    with engine.begin() as conn:
        current = _snapshot(conn, **subject, lock=True)
        if digest(current) != digest(after):
            raise RuntimeError("预估回滚遇到并发修改，已保留审计且未覆盖后续记录，请核对")
        for name, (_, pk) in TABLES.items():
            for row in before[name]:
                _write(conn, name, row, {k: v for k, v in row.items() if k != pk})
        _event(conn, before, key="artwork-estimate-rollback:" + change["key"],
               operator=operator, operator_uid=operator_uid, rollback=True,
               detail=dict(reason="确认库保存失败，恢复原预估", key=change["key"]))


def change(db, engine, *, sku="", group_id=None, group_type=None, sets, member_sets=None, expected_token,
           operator, operator_uid=None, reason):
    reason = str(reason or "").strip()
    if not reason or len(reason) > 500:
        raise ValueError("请填写修改原因（1~500 字）")
    changed = None
    key = digest([sku, group_id, group_type, expected_token, sets, member_sets, operator_uid, reason])
    replacements = []
    try:
        with engine.connect() as conn:
            preview = _snapshot(conn, sku=sku, group_id=group_id)
        rows = _reviews(db, preview, lock=True)
        with engine.begin() as conn:
            before = _snapshot(conn, sku=sku, group_id=group_id, lock=True)
            if _token(rows, before) != expected_token:
                raise ValueError("预估、作图或确认记录已变化，请刷新后重试")
            target = _target_snapshot(before, rows, group_type)
            total, demands = _demands(target, sets, member_sets)
            if target.get("reconciledGroupBaseline") and total != before["groups"][0]["completed_sets"]:
                raise ValueError("请先按原整组交付套数纠正关联类型，再修改套数")
            plans = _review_plan(rows, total, demands, target)
            review_before = [{c.name: getattr(r, c.name) for c in Review.__table__.columns}
                             for r in _active(rows)] if target.get("simpleTypeChange") else []
            replacements = (_replace_type_reviews(db, rows, target, total, demands, key=key)
                            if target.get("simpleTypeChange") else _replace_reviews(db, plans, key=key))
            _set_required(conn, target, total, demands, operator=operator,
                          operator_uid=operator_uid, version=key)
            _mirror_completed(conn, target, total, demands, plans)
            if target.get("typeChanged"):
                _write(conn, "groups", before["groups"][0], {"group_type": group_type})
            after = _snapshot(conn, sku=sku, group_id=group_id, lock=True)
            changed = dict(key=key, before=before, after=after, reason=reason,
                           reviewIds=[r["id"] for r in review_before] if review_before else [r.id for r, _, _ in plans],
                           reviewBefore=review_before, replacementIds=[r.id for r in replacements],
                           replacementKeys=[r.submission_key for r in replacements])
            _event(conn, before, key="artwork-estimate:" + key, operator=operator,
                   operator_uid=operator_uid, detail=changed)
        db.commit()
        return dict(ok=True, sku=before["sku"], groupId=before["groupId"], sets=float(total),
                    groupType=after["groups"][0]["group_type"] if after["groups"] else None,
                    memberSets={k: float(v) for k, v in demands.items()}, changed=True,
                    reviewIds=[r.id for r in replacements])
    except Exception:
        db.rollback()
        if changed is not None:
            keys = changed["replacementKeys"]
            if keys:
                try:
                    persisted = db.query(Review).filter(Review.submission_key.in_(keys)).all()
                except Exception as exc:
                    raise RuntimeError("确认库提交结果不明，已保留预估和审计，请核对后重试") from exc
                if len(persisted) == len(keys):
                    return dict(ok=True, sku=changed["before"]["sku"], groupId=changed["before"]["groupId"],
                                groupType=changed["after"]["groups"][0]["group_type"] if changed["after"]["groups"] else None,
                                sets=float(sets), changed=True, reviewIds=[r.id for r in persisted])
            _restore(engine, changed, operator=operator, operator_uid=operator_uid)
        raise


def notify_changed_reviews(db, review_ids):
    """Quantity edits preserve delivery state and no longer request confirmation."""
    return {"notified": 0}
