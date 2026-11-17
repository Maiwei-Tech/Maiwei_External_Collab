"""Live task projection plus isolated, versioned tracking notes/history."""
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, func, inspect, select, text, update
from sqlalchemy.exc import IntegrityError

from listing.artwork_tracking_models import ArtworkTrackingRecord as Record
from listing.artwork_tracking_schemas import HistoryFields, TrackingRecordFields
from listing.additional_artwork_models import ArtworkAdditionalRequest
from listing.constants import (
    LISTING_ARTWORK_TASKS_TABLE as TASKS, LISTING_ARTWORK_GROUPS_TABLE as GROUPS,
    LISTING_ARTWORK_GROUP_MEMBERS_TABLE as MEMBERS, LISTING_PRODUCT_MASTER_TABLE as MASTER,
    business_line_filter_sql, biz_line_of,
)
from listing.services.artwork_workload import workload_from_source
from listing.sets_review_models import ArtworkSetsReview as Review

LIMIT = 20000
STATUSES = {"pending": "待分配", "assigned": "进行中", "uploading": "上传中",
            "review": "待审核", "rejected": "退回修改", "done": "已完成",
            "delivered": "已交付待核实", "cancelled": "已取消", "historical": "历史完成",
            "archived": "历史已作废", "unknown": "状态待核实"}


class ConflictError(ValueError):
    pass


def now():
    return datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)


def stamp(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def amount(value):
    return None if value is None else float(value)


def bounded(rows):
    if len(rows) > LIMIT:
        raise ValueError("跟进记录超过当前查询上限，请联系管理员分期归档后重试")
    return rows


def native_sources(engine):
    
    with engine.connect() as conn:
        tasks = bounded(list(conn.execute(text(f"""
            SELECT t.*, m.product_name, m.main_image_url, m.is_combo,
                   m.image_uploaded_at AS master_image_uploaded_at
            FROM {TASKS} t LEFT JOIN {MASTER} m ON m.sku = t.sku
            WHERE {business_line_filter_sql('t.sku', 'jingpu')}
              AND TRIM(t.sku) <> ''
              AND COALESCE(t.artwork_required, m.artwork_required, 0) = 1
              AND t.task_status NOT IN ('unconfirmed','not_required','cancelled')
            ORDER BY t.id LIMIT {LIMIT + 1}
        """)).mappings()))
        groups = bounded(list(conn.execute(text(f"""
            SELECT g.* FROM {GROUPS} g WHERE g.status = 'active'
            AND EXISTS (SELECT 1 FROM {MEMBERS} gm WHERE gm.group_id = g.id)
            AND NOT EXISTS (SELECT 1 FROM {MEMBERS} gm WHERE gm.group_id = g.id
                            AND NOT ({business_line_filter_sql('gm.sku', 'jingpu')}))
            ORDER BY g.id LIMIT {LIMIT + 1}
        """)).mappings()))
        members = bounded(list(conn.execute(text(f"""
            SELECT gm.group_id, gm.sku, m.product_name, m.main_image_url
            FROM {MEMBERS} gm JOIN {GROUPS} g ON g.id = gm.group_id
            LEFT JOIN {MASTER} m ON m.sku = gm.sku
            WHERE g.status = 'active' AND {business_line_filter_sql('gm.sku', 'jingpu')}
            ORDER BY gm.group_id, gm.sort_order, gm.sku LIMIT {LIMIT + 1}
        """)).mappings()))
    return project_native(tasks, groups, members)


def project_native(tasks, groups, members):
    from listing.services.artwork_dashboard import _artwork_combo_root_sku
    by_sku = {row["sku"]: dict(row) for row in tasks}
    grouped, covered, out = {}, set(), []
    explicit_members = {member["sku"] for member in members}
    combo_children = {}
    for row in tasks:
        root = _artwork_combo_root_sku(row["sku"])
        if (root != row["sku"] and by_sku.get(root, {}).get("is_combo") == 1
                and row["sku"] not in explicit_members):
            combo_children.setdefault(root, []).append(dict(row))
    for member in members:
        grouped.setdefault(member["group_id"], []).append(dict(member))

    def make(row, children, kind):
        snapshots = [workload_from_source(child.get("source_json")) or
                     {"deliverableType": "standard", "factor": 1} for child in children]
        types = {snapshot["deliverableType"] for snapshot in snapshots}
        delivery = next(iter(types)) if len(types) == 1 else "unknown"
        owner = str(row.get("designer") or "").strip()
        if owner in {"待分配", "未分配", "无", "不做", "先不做"}:
            owner = ""
        raw_status = row.get("task_status") or "unassigned"
        status = ("delivered" if raw_status in {"done", "completed"} else
                  "rejected" if raw_status in {"returned", "rejected", "revision_pending"} else
                  "cancelled" if raw_status in {"cancelled", "not_required"} else
                  "assigned" if owner else "pending")
        languages = list(dict.fromkeys(c.get("image_language") for c in children if c.get("image_language")))
        developers = list(dict.fromkeys(c.get("developer") or row.get("developer") or "" for c in children))
        return {"key": f"{kind}:{row['id']}", "source": kind, "sourceId": row["id"],
                "groupType": row.get("group_type"),
                "members": [{"sku": c["sku"], "requiredSets": amount(c.get("required_sets"))} for c in children],
                "skus": [c["sku"] for c in children], "productName": children[0].get("product_name") or "",
                "products": [{"sku": c["sku"], "name": c.get("product_name") or "",
                              "imageUrl": c.get("main_image_url") or ""} for c in children],
                "developer": "、".join(filter(None, developers)), "developers": developers,
                "designer": owner, "imageLanguage": " / ".join(languages),
                "deliverableType": delivery, "status": status,
                "requiredSets": amount(row.get("required_sets")),
                "completedSets": amount(row.get("completed_sets")) if delivery != "unknown" else None,
                "createdAt": stamp(row.get("confirmed_at") or row.get("created_at")),
                "assignedAt": stamp(row.get("assigned_at")),
                "completedAt": stamp(row.get("image_uploaded_at") or row.get("master_image_uploaded_at") or row.get("completed_at")),
                "requirementNote": row.get("artwork_note") or (row.get("note") if kind == "group" else "") or "",
                "reviewSku": children[0]["sku"], "reviewStatus": "", "approvedAt": ""}

    for group in groups:
        children = [{**member, **by_sku.get(member["sku"], {})} for member in grouped.get(group["id"], [])]
        if not children:
            continue
        
        if covered.intersection(child["sku"] for child in children):
            raise ValueError("发现 SKU 同时属于多个有效作图组，请先核对关联组")
        covered.update(child["sku"] for child in children)
        item = make(group, children, "group")
        
        for child in children:
            for component in combo_children.get(child["sku"], []):
                covered.add(component["sku"])
                item["skus"].append(component["sku"])
                item["products"].append({"sku": component["sku"], "name": component.get("product_name") or "",
                                         "imageUrl": component.get("main_image_url") or ""})
                developer = component.get("developer") or child.get("developer") or group.get("developer") or ""
                if developer not in item["developers"]:
                    item["developers"].append(developer)
        item["developer"] = "、".join(filter(None, item["developers"]))
        out.append(item)
    implicit_children = {child["sku"] for children in combo_children.values() for child in children}
    for row in tasks:
        if row["sku"] not in covered and row["sku"] not in implicit_children:
            out.append(make(row, [row, *combo_children.get(row["sku"], [])], "task"))
    return out


def apply_reviews(db, items):
    skus = {sku for item in items for sku in item["skus"]}
    if not skus:
        return
    latest = (select(func.max(Review.id).label("id")).where(Review.sku.in_(skus))
              .group_by(Review.sku, Review.group_id).subquery())
    reviews = db.query(Review).join(latest, latest.c.id == Review.id).all()
    by_subject = {}
    for row in reviews:
        snapshot = row.workload_snapshot or {}
        if snapshot.get("quantityOwner") == "artwork_manager" and snapshot.get("deliveryReady") is not True:
            continue
        subject = ("group", row.group_id) if row.group_id else ("sku", row.sku)
        by_subject.setdefault(subject, []).append(row)
    for item in items:
        subjects = [("sku", sku) for sku in item["skus"]]
        if item["source"] == "group":
            subjects.append(("group", item["sourceId"]))
        matched = [row for subject in subjects for row in by_subject.get(subject, [])
                   if row.designer_name == item["designer"] and row.status in {"pending", "rejected", "approved", "completed"}
                   and (not item["assignedAt"] or stamp(row.created_at) >= item["assignedAt"])]
        if not matched:
            continue
        pending = [row for row in matched if row.status in {"pending", "rejected"}]
        chosen = max(pending or matched, key=lambda row: row.id)
        item.update(reviewStatus=chosen.status, reviewSku=chosen.sku,
                    approvedAt=stamp(chosen.decided_at), reviewId=chosen.id)
        if chosen.status in {"pending", "rejected"}:
            item["status"] = "review" if chosen.status == "pending" else "rejected"
        elif item["status"] == "delivered" and chosen.status == "completed":
            item["status"] = "done"
        elif (item["status"] == "delivered" and chosen.status == "approved" and chosen.decided_at
              and stamp(chosen.decided_at) >= item["completedAt"]):
            item["status"] = "done"


def additional_sources(db):
    from listing.services.artwork_additional import final_sets_unit
    rows = bounded(db.query(ArtworkAdditionalRequest).filter(
        ArtworkAdditionalRequest.business_line == "jingpu").order_by(
        ArtworkAdditionalRequest.id).limit(LIMIT + 1).all())
    return [{"key": f"additional:{row.id}", "source": "additional", "sourceId": row.id,
             "sourceVersion": row.version, "creatorUid": row.creator_uid,
             "designerUid": row.designer_uid, "skus": row.member_skus, "products": row.products,
             "productName": (row.products[0].get("name") if row.products else "") or "",
             "developer": "、".join(dict.fromkeys(p.get("developer") or "" for p in row.products)),
             "developers": [p.get("developer") or "" for p in row.products],
             "designer": row.designer_name or "", "imageLanguage": row.image_language,
             "deliverableType": row.deliverable_type, "status": row.status,
             "requiredSets": amount(row.required_sets),
             "completedSets": amount(row.final_sets) if final_sets_unit(row) == "actual" else None,
             "createdAt": stamp(row.created_at), "assignedAt": stamp(row.assigned_at),
             "completedAt": stamp(row.submitted_at), "approvedAt": stamp(row.approved_at),
             "requirementNote": row.note, "reviewStatus": "", "reviewSku": ""}
            for row in rows]


def historical_item(row):
    data = row.data
    return {**data, "key": row.source_key, "source": "history", "sourceId": None,
            "products": [{"sku": sku, "name": data["productName"]} for sku in data["skus"]],
            "developers": [data["developer"]], "requiredSets": None,
            "completedSets": amount(data["completedSets"]), "createdAt": stamp(row.created_at),
            "completedAt": data["completedDate"], "assignedAt": "", "approvedAt": "",
            "status": "archived" if data.get("archived") else "historical",
            "requirementNote": "", "reviewStatus": "", "reviewSku": ""}


def visible(item, rights):
    if rights["canManage"]:
        selected = rights.get("viewDesigner")
        if selected:
            return (item.get("designerUid") == selected["id"] if item["source"] == "additional"
                    else item["designer"] == selected["name"])
        return True
    if item["source"] == "additional":
        return (item.get("designerUid") == rights["userId"] and rights["artist"]
                or item.get("creatorUid") == rights["userId"] and rights["operations"])
    if rights["artist"]:
        return bool(rights.get("uniqueArtistName") and item["designer"] == rights["name"])
    return bool(rights["operations"] and item["developers"]
                and set(item["developers"]) <= set(rights["developerNames"]))


def can_complete(item, rights):
    if item["source"] == "history" or item["status"] in {"pending", "cancelled", "archived"}:
        return False
    if not item["designer"]:
        return False
    if rights["canManage"]:
        return True
    if not rights["artist"]:
        return False
    if item["source"] == "additional":
        return item.get("designerUid") == rights["userId"]
    return bool(rights.get("uniqueArtistName") and item["designer"] == rights["name"])


def developer_teams(engine, names):
    """Current operators' teams come from stores, then the contact directory."""
    names = sorted({str(name or "").strip() for name in names if str(name or "").strip()})
    if not names:
        return {}
    teams = {}
    with engine.connect() as conn:
        if inspect(conn).has_table("amz_shop_list"):
            rows = conn.execute(text(
                "SELECT TRIM(Merchandising) AS person, TRIM(Marketing_Team) AS team "
                "FROM amz_shop_list WHERE TRIM(Merchandising) IN :names "
                "AND TRIM(COALESCE(Marketing_Team, '')) <> '' "
                "GROUP BY TRIM(Merchandising), TRIM(Marketing_Team)"
            ).bindparams(bindparam("names", expanding=True)), {"names": names}).mappings()
            for row in rows:
                teams.setdefault(row["person"], set()).add(row["team"])
        missing = [name for name in names if name not in teams]
        if missing and inspect(conn).has_table("user_ids"):
            from listing.services.artwork_perf_report import _team_from_dept
            rows = conn.execute(text("SELECT `姓名` AS person, `部门` AS department FROM user_ids")).mappings()
            for row in rows:
                name = str(row["person"] or "").split("|", 1)[0].strip()
                team = _team_from_dept(row["department"])
                if name in missing and team:
                    teams.setdefault(name, set()).add(team)
    return teams


def list_items(db, engine, rights):
    items = native_sources(engine)
    apply_reviews(db, items)
    items.extend(additional_sources(db))
    records = bounded(db.query(Record).limit(LIMIT + 1).all())
    metadata = {row.source_key: row for row in records}
    items.extend(historical_item(row) for row in records if row.source_key.startswith("history:"))
    current_names = {row["id"]: row["name"] for row in rights["activeDesigners"]}
    result = []
    for item in items:
        
        if not item["skus"] or not all(str(sku or "").strip() and biz_line_of(sku) == "jingpu"
                                      for sku in item["skus"]):
            continue
        if not visible(item, rights):
            continue
        if item["source"] == "additional":
            item["designer"] = current_names.get(item["designerUid"], item["designer"])
        stored = metadata.get(item["key"])
        fields = TrackingRecordFields.model_validate({key: value for key, value in (stored.data if stored else {}).items()
                                               if key in TrackingRecordFields.model_fields}).model_dump(mode="json")
        item.update(fields, version=stored.version if stored else 0,
                    updatedAt=stamp(stored.updated_at) if stored else "", canManage=rights["canManage"],
                    canComplete=can_complete(item, rights))
        if item["source"] == "history":
            item["completionDate"] = item["completedDate"]
        item["overdue"] = bool(item["dueDate"] and item["dueDate"] < now().date().isoformat()
                               and item["status"] not in {"done", "cancelled", "historical", "archived"})
        item["statusLabel"] = STATUSES.get(item["status"], STATUSES["unknown"])
        result.append(item)
    teams = developer_teams(engine, (name for item in result if item["source"] != "history"
                                     for name in item["developers"]))
    for item in result:
        if item["source"] != "history":
            item["team"] = " / ".join(sorted({team for name in item["developers"] for team in teams.get(name, set())}))
    return sorted(result, key=lambda item: (item["createdAt"], item["key"]), reverse=True)


def filter_items(items, *, search="", month="", completionMonth="", designer="", developer="", team="", status="",
                 deliverableType="", source="", overdue=False):
    result = []
    for item in items:
        if not status and item["status"] == "archived":
            continue
        if any(value and item[key] != value for key, value in {
            "designer": designer, "team": team, "status": status,
            "deliverableType": deliverableType, "source": source}.items()):
            continue
        if developer and developer not in item["developers"]:
            continue
        if overdue and not item["overdue"]:
            continue
        
        if month and not item["completedAt"].startswith(month):
            continue
        if completionMonth and not (item.get("completionDate") or item.get("completedAt") or "").startswith(completionMonth):
            continue
        if search.casefold() not in " ".join([*item["skus"], item["productName"], item["developer"],
                                              item["designer"], item["contact"], item["team"]]).casefold():
            continue
        result.append(item)
    return result


def summary(items):
    return {"total": len(items), "pending": sum(i["status"] == "pending" for i in items),
            "skuCount": len({str(sku).strip().casefold() for item in items for sku in item["skus"]}),
            "working": sum(i["status"] in {"assigned", "uploading", "rejected"} for i in items),
            "review": sum(i["status"] == "review" for i in items),
            "overdue": sum(i["overdue"] for i in items),
            "deliveredSets": float(sum(Decimal(str(i["completedSets"])) for i in items
                if i["source"] != "history" and i["status"] in {"done", "delivered", "review"}
                and i["completedSets"] is not None)),
            "historySets": float(sum(Decimal(str(i["completedSets"])) for i in items
                if i["status"] == "historical" and i["completedSets"] is not None)),
            "unknownSets": sum(i["completedSets"] is None for i in items)}


def history_fingerprint(data):
    identity = [sorted(sku.casefold() for sku in data["skus"]), data["deliverableType"],
                data["designer"], data["completedDate"]]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def save_record(db, *, key, data, expected_version, actor, reason, historical=False):
    fields = (HistoryFields if historical else TrackingRecordFields).model_validate(data).model_dump(mode="json")
    fingerprint = history_fingerprint(fields) if historical else None
    row = db.get(Record, key)
    current_version = row.version if row else 0
    if expected_version != current_version:
        raise ConflictError("记录已被修改，请刷新后核对，不能覆盖其他人的修改")
    event = {"at": stamp(now()), "actorUid": actor.id, "actorName": actor.full_name or actor.username,
             "reason": reason, "before": row.data if row else None, "after": fields}
    values = dict(data=fields, history_fingerprint=fingerprint, version=current_version + 1,
                  audit=[*(row.audit if row else []), event], updated_at=now())
    try:
        if row:
            result = db.execute(update(Record).where(Record.source_key == key, Record.version == expected_version)
                                .values(**values).execution_options(synchronize_session=False))
            if result.rowcount != 1:
                raise ConflictError("记录已被修改，请刷新后重试")
        else:
            db.add(Record(source_key=key, created_at=now(), **values))
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("此记录或同组同日同美工的历史记录已存在，请刷新后核对") from None
    db.expire_all()
    return db.get(Record, key)
