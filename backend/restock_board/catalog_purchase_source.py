"""Catalogue registration/ownership and normal destination stores; no Offer required."""
from collections import defaultdict
from datetime import datetime, timezone
import json
import re

from fastapi import HTTPException
from sqlalchemy import bindparam, func, text
from sqlalchemy.exc import SQLAlchemyError

from auth.developer_grant import product_developer_scope_names
from auth.models import User
from listing import router as listing_access
from mwkj2_api.inventory_router import _resolve_restock_operator_scope
from new_product_shipping.service import product_status
from supply_chain.models import RegistrationJob, Task

SELECT = """SELECT /*+ MAX_EXECUTION_TIME(3000) */ p.id AS product_id,p.sku AS local_sku,p.product_name,p.pic_url,
    p.product_developer,p.cg_opt_username,p.is_combo,p.global_tags,p.create_time,p.open_status,p.status_text,
    m.lingxing_product_id AS master_product_id,m.developer AS master_developer,m.source_json
    FROM productlist p LEFT JOIN listing_product_master m ON m.sku=p.sku"""


def parsed(value):
    if isinstance(value, str):
        try: return json.loads(value)
        except ValueError: return {}
    return value if isinstance(value, dict) else {}


def created_at(value):
    if isinstance(value, bool): return None
    try:
        number = int(value)
        return datetime.fromtimestamp(number, timezone.utc) if number > 0 else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def registration_context(db, skus):
    if not skus: return {}
    
    rows = db.query(Task, RegistrationJob, User.full_name).join(RegistrationJob, RegistrationJob.task_id == Task.id).join(
        User, User.id == Task.requester_id).filter(func.lower(Task.sku).in_(sorted({sku.casefold() for sku in skus})),
        User.is_active.is_(True)).order_by(RegistrationJob.id.desc()).limit(501).all()
    if len(rows) > 500: raise HTTPException(503, "商品录入归属记录超出核对范围，请缩小范围")
    result = defaultdict(list)
    seen = set()
    for task, job, name in rows:
        if task.id in seen: continue
        seen.add(task.id)
        progress = job.progress or {}
        if job.status == "completed" and (progress.get("checks") or {}).get("product", {}).get("status") == "passed":
            result[task.sku].append(dict(product_id=progress.get("product_id"), requester_id=task.requester_id,
                requester=name, developer=(job.snapshot or {}).get("developer")))
        else:
            result[task.sku].append(dict(pending_registration=True, registration_status=job.status))
    return result


def valid_operator_name(name):
    value = str(name or "").strip().lstrip("\ufeff'").strip()
    return bool(value and not value.startswith("=")
        and value.upper() not in {"#REF!", "#N/A", "#VALUE!", "#NAME?", "#DIV/0!", "#NUM!", "#NULL!", "#SPILL!", "#CALC!"}
        and not re.match(r"(?i)^(?:_xlfn\.)?(?:DISPIMG|IMAGE)\s*\(", value))


def owner_of(row, registrations):
    owner, kind, reason = _owner_of(row, registrations)
    if owner and not valid_operator_name(owner):
        return None, "unknown", "商品责任人字段含Excel公式或错误值，请先修正归属资料"
    return owner, kind, reason


def _owner_of(row, registrations):
    records = [item for sku, items in registrations.items() if sku.casefold() == row["local_sku"].casefold()
               for item in items]
    meta = parsed(row.get("source_json"))
    transfer = meta.get("artwork_deadline_transfer")
    master = str(row.get("master_developer") or "").strip()
    developer = str(row.get("product_developer") or "").strip()
    linked = row.get("master_product_id") == row["product_id"]
    if transfer:
        receiver = str(transfer.get("receiver") or "").strip() if isinstance(transfer, dict) else ""
        return (receiver, "ownership_transfer", None) if linked and receiver else (None, "unknown", "商品移交记录与当前产品ID不一致")
    if row.get("master_product_id") is not None and not linked:
        return None, "unknown", "商品主档映射与当前产品ID不一致"
    if any(item.get("pending_registration") for item in records):
        reason = "商品录入核验已阻断，请到“商品录入”处理后重新核对" if any(
            item.get("registration_status") == "blocked" for item in records) else "商品最新录入核验尚未完成"
        return None, "unknown", reason
    matched = [item for item in records if type(item.get("product_id")) is int and item["product_id"] == row["product_id"]]
    if matched:
        names = {str(item.get("requester") or "").strip() for item in matched} - {""}
        declared = {str(item.get("developer") or "").strip() for item in matched} - {""}
        current = master or developer
        if len(names) != 1 or names != declared or (current and current not in declared):
            return None, "unknown", "录入责任人与当前商品归属需要核对"
        return next(iter(names)), "supply_chain_requester", None
    if master and developer and master != developer:
        return None, "unknown", "商品主档与领星开发人归属不一致"
    name = master or developer
    return (name, "catalog_developer", None) if name else (None, "unknown", "商品责任人缺失")


def hydrate(conn, db, user, rows):
    keys = sorted({row["local_sku"] for row in rows})
    registrations = registration_context(db, keys)
    query = text("SELECT /*+ MAX_EXECUTION_TIME(3000) */ id,sku FROM productlist WHERE sku IN :skus LIMIT 1001").bindparams(bindparam("skus", expanding=True))
    identities = conn.execute(query, {"skus": keys}).mappings().all() if keys else []
    if len(identities) > 1000: raise HTTPException(503, "商品映射超出核对范围")
    by_sku = defaultdict(set)
    for item in identities: by_sku[str(item["sku"]).casefold()].add(item["id"])
    for row in rows:
        if row.get("_live_registration"):
            by_sku[row["local_sku"].casefold()].add(row["product_id"])
    links = conn.execute(text("""SELECT DISTINCT local_sku FROM listing WHERE local_sku IN :skus
        AND status='1' AND is_delete='0' AND TRIM(asin)<>'' AND TRIM(seller_sku)<>''""").bindparams(
        bindparam("skus", expanding=True)), {"skus": keys}).mappings().all() if keys else []
    linked_skus = {item["local_sku"] for item in links}
    names = set(product_developer_scope_names(user, db))
    full_read, full_write = listing_access._has_full_product_read_scope(user), listing_access._has_full_product_scope(user)
    operators = _resolve_restock_operator_scope(user, db)
    out = []
    for raw in rows:
        row = dict(raw)
        owner, ownership, reason = owner_of(row, registrations)
        transfer = parsed(row.get("source_json")).get("artwork_deadline_transfer") or {}
        uncertain_names = {str(row.get(key) or "").strip() for key in ("product_developer", "master_developer")}
        if isinstance(transfer, dict): uncertain_names.add(str(transfer.get("receiver") or "").strip())
        visible = full_read or owner in names or (owner is None and bool(uncertain_names & names))
        if not visible: continue
        if len(by_sku[row["local_sku"].casefold()]) != 1:
            reason = "同SKU存在多个产品ID，首采归属待核"
        disabled = row.get("open_status") == 0 or any(word in str(row.get("status_text") or "") for word in ("禁用", "停用", "删除"))
        if disabled: reason = "登记商品当前已停用，请先核实商品状态"
        can_write = bool(owner and (full_write or owner in names) and (operators is None or owner in operators) and not reason)
        status, _, _ = product_status("", row["local_sku"], {}, row.get("global_tags"))
        out.append({**row, "source_kind": "catalog", "operator": owner, "ownership_source": ownership,
            "purchaser": str(row.get("cg_opt_username") or "").strip() or None,
            "product_status": status, "can_purchase": can_write, "reason": reason if reason else None if can_write else "当前账号只有商品读取权限",
            "has_offer": row["local_sku"] in linked_skus, "image_url": row.get("pic_url") or None,
            "created_at": created_at(row.get("create_time"))})
    return out


def resolve(conn, db, user, identity, *, write=True):
    rows = conn.execute(text(SELECT+" WHERE p.id=:id LIMIT 2"), {"id": identity.product_id}).mappings().all()
    if not rows:
        from .catalog_purchase_fresh import load
        rows = load(conn, db, user, [identity.local_sku])
    if len(rows) != 1 or rows[0]["local_sku"] != identity.local_sku:
        raise HTTPException(409, "商品登记身份已变化，请重新查询")
    if rows[0]["product_id"] != identity.product_id:
        raise HTTPException(409, "商品登记身份已变化，请重新查询")
    values = hydrate(conn, db, user, rows)
    if not values: raise HTTPException(403, "无权访问该商品")
    row = values[0]
    if write and not row["can_purchase"]:
        raise HTTPException(403 if not row["reason"] or "权限" in row["reason"] else 409, row["reason"] or "无权提交该商品采购")
    return row


def resolve_batch(conn, db, user, identities, *, write=True):
    if len({item.product_id for item in identities}) != len(identities) or len({item.local_sku for item in identities}) != len(identities):
        raise HTTPException(422, "同一商品只能加入本批一次")
    statement = text(SELECT + " WHERE p.id IN :ids LIMIT 101").bindparams(bindparam("ids", expanding=True))
    raw = conn.execute(statement, {"ids": [item.product_id for item in identities]}).mappings().all()
    missing = [item.local_sku for item in identities if item.product_id not in {row["product_id"] for row in raw}]
    if missing:
        from .catalog_purchase_fresh import load
        raw = list(raw) + load(conn, db, user, missing)
    if len(raw) != len(identities):
        raise HTTPException(409, "本批商品登记身份已变化，请重新查询")
    by_id = {row["product_id"]: row for row in raw}
    if any(item.product_id not in by_id or by_id[item.product_id]["local_sku"] != item.local_sku for item in identities):
        raise HTTPException(409, "本批商品登记身份已变化，请重新查询")
    visible = {row["product_id"]: row for row in hydrate(conn, db, user, raw)}
    if any(item.product_id not in visible for item in identities):
        raise HTTPException(403, "无权访问本批部分商品")
    rows = [visible[item.product_id] for item in identities]
    if write and any(not row["can_purchase"] for row in rows):
        raise HTTPException(409, "本批商品有登记核验或采购权限待处理，请刷新新品清单核对")
    if len({row["operator"] for row in rows}) != 1:
        raise HTTPException(409, "本批商品当前归属不同运营，请分批办理")
    return rows


def shops(conn, allowed, operator=None):
    query = text("""SELECT sid,Shop_Name AS name,Merchandising AS operator FROM amz_shop_list
        WHERE Store_status='正常'"""+(" AND sid IN :sids" if allowed is not None else "")+(" AND Merchandising=:operator" if operator else "")+" ORDER BY Shop_Name LIMIT 501")
    if allowed is not None:
        query = query.bindparams(bindparam("sids", expanding=True))
    rows = conn.execute(query, {"sids": sorted({str(value) for value in allowed}) if allowed is not None else None, "operator": operator}).mappings().all()
    if len(rows) > 500: raise HTTPException(503, "可用采购店铺范围过大")
    return [dict(sid=str(row["sid"]), name=row["name"], operator=row["operator"]) for row in rows if str(row["sid"]).isdigit() and int(row["sid"]) > 0 and (operator is None or row["operator"] == operator)]


def destination(conn, allowed, sid, operator):
    if allowed is not None and sid not in {str(value) for value in allowed}:
        raise HTTPException(403, "无权访问采购目的店铺")
    row = next((row for row in shops(conn, allowed, operator) if row["sid"] == sid), None)
    if row is None: raise HTTPException(422, "目的店铺不存在或当前不正常")
    return row


def first_purchase_predicate(conn):
    """SQL equivalent of first_state(coverage=False), before count and pagination."""
    from .catalog_purchase_check import CANCELLED
    cancelled = ",".join(str(value) for value in sorted(CANCELLED))
    binary = "BLOB" if conn.dialect.name == "sqlite" else "BINARY"
    def identity(alias):
        
        return f"""{alias}.sku=p.sku COLLATE utf8mb4_0900_ai_ci AND {alias}.product_id=p.id
            AND CAST(TRIM({alias}.sku) AS {binary})=CAST(p.sku AS {binary})"""
    order = f"""SELECT 1 FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
        WHERE {identity('i')} AND i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0
          AND (o.status IS NULL OR o.status NOT IN ({cancelled})) AND COALESCE(o.sub_status,0)<>7"""
    return f"""CASE
        WHEN EXISTS ({order} AND o.status=9 AND i.quantity_real>0) THEN 'purchased'
        WHEN EXISTS ({order} AND o.status=2 AND i.quantity_real>0) THEN 'ordered'
        WHEN EXISTS (SELECT 1 FROM erp_purchase_plans pp WHERE {identity('pp')}
            AND (pp.status IS NULL OR pp.status NOT IN ({cancelled})))
          OR EXISTS ({order}) THEN 'planned'
        ELSE 'unknown' END"""


def operator_options(conn, db, user):
    """Stable product-read scope, independent of the current queue page or filters."""
    names = set(product_developer_scope_names(user, db))
    if listing_access._has_full_product_read_scope(user):
        rows = conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(3000) */ DISTINCT name FROM (
            SELECT product_developer AS name FROM productlist
            UNION ALL SELECT developer AS name FROM listing_product_master
            UNION ALL SELECT JSON_UNQUOTE(JSON_EXTRACT(
                CASE WHEN JSON_VALID(m.source_json) THEN m.source_json ELSE '{}' END,
                '$.artwork_deadline_transfer.receiver')) AS name
                FROM listing_product_master m JOIN productlist p ON m.sku=p.sku AND m.lingxing_product_id=p.id
                WHERE m.source_json LIKE '%"artwork_deadline_transfer"%'
            ) candidates WHERE name IS NOT NULL AND TRIM(name)<>'' ORDER BY name LIMIT 501""")).scalars().all()
        if len(rows) > 500:
            raise HTTPException(503, "运营候选范围过大，请联系管理员核查")
        names.update(rows)
    return sorted({str(name).strip() for name in names if valid_operator_name(name)})


def queue_source(conn, db, user, operator, search, page, page_size, first_purchase_status=None, product_ids=None):
    if operator and not valid_operator_name(operator):
        raise HTTPException(422, "运营名称无效，请重新选择运营")
    names = set(product_developer_scope_names(user, db))
    full = listing_access._has_full_product_read_scope(user)
    if operator and not full and operator not in names: raise HTTPException(403, "无权查看该运营商品")
    scope_names = {operator} if operator else names
    owned = []
    if not full or operator:
        owned = db.query(RegistrationJob.progress).join(Task, Task.id == RegistrationJob.task_id).join(User, User.id == Task.requester_id).filter(
            User.full_name.in_(scope_names), RegistrationJob.status == "completed").limit(501).all()
        if len(owned) > 500: raise HTTPException(503, "运营商品归属范围过大，请用SKU查询")
    where, params, expanding = [], {}, []
    if product_ids is not None:
        where.append("p.id IN :product_ids")
        params["product_ids"] = sorted(set(product_ids))
        expanding.append("product_ids")
    if not full or operator:
        where.append("""(CASE WHEN JSON_EXTRACT(m.source_json,'$.artwork_deadline_transfer') IS NOT NULL
            THEN JSON_UNQUOTE(JSON_EXTRACT(m.source_json,'$.artwork_deadline_transfer.receiver')) IN :names
            ELSE (COALESCE(NULLIF(m.developer,''),p.product_developer) IN :names OR p.id IN :owned) END)""")
        params.update(names=sorted(scope_names), owned=[value["product_id"] for row in owned if isinstance((value:=row[0]), dict) and type(value.get("product_id")) is int])
        expanding.extend(("names", "owned"))
    terms = [term for term in re.split(r"[\s,，;；]+", search.strip()) if term]
    if len(terms) > 100: raise HTTPException(422, "每次最多查询100个SKU或关键词")
    if terms:
        if len(terms) > 1:
            where.append("p.sku IN :terms")
            params["terms"] = terms
            expanding.append("terms")
        else:
            where.append("(p.sku LIKE :term OR p.product_name LIKE :term)")
            params["term"] = "%"+terms[0].replace("%", "\\%").replace("_", "\\_")+"%"
    
    tags = "(CASE WHEN JSON_VALID(p.global_tags) THEN p.global_tags ELSE '[]' END)"
    old = " OR ".join(f"JSON_CONTAINS({tags},JSON_OBJECT('tag_name','{grade}'))" for grade in ("S", "A", "B", "C", "D"))
    new = " OR ".join(f"JSON_CONTAINS({tags},JSON_OBJECT('tag_name','{grade}'))" for grade in ("NEW", "新A", "新B", "新C", "新D"))
    where.append(f"NOT (({old}) AND NOT ({new}))")
    if first_purchase_status:
        
        where.append("0=1" if first_purchase_status == "first_pending" else "("+first_purchase_predicate(conn)+")=:first_purchase_status")
        params["first_purchase_status"] = first_purchase_status
    suffix = " WHERE "+" AND ".join(where) if where else ""
    query = text(SELECT+suffix+" ORDER BY p.id DESC LIMIT :length OFFSET :offset")
    count = text("SELECT /*+ MAX_EXECUTION_TIME(3000) */ COUNT(*) FROM productlist p LEFT JOIN listing_product_master m ON m.sku=p.sku"+suffix)
    for key in expanding:
        query = query.bindparams(bindparam(key, expanding=True))
        count = count.bindparams(bindparam(key, expanding=True))
    try:
        total = conn.execute(count, params).scalar()
        rows = conn.execute(query, {**params, "length": page_size, "offset": (page-1)*page_size}).mappings().all()
    except SQLAlchemyError:
        if first_purchase_status:
            raise HTTPException(503, "首次采购状态暂不可读取，请稍后重试")
        raise
    result = hydrate(conn, db, user, rows)
    if len(result) != len(rows) or operator and any(row["operator"] not in (None, operator) for row in result):
        raise HTTPException(503, "商品归属与查询范围不一致，请先核对资料；本次未返回不完整分页")
    if terms and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,99}", term) for term in terms):
        existing = conn.execute(text("SELECT sku FROM productlist WHERE sku IN :skus LIMIT 101")
            .bindparams(bindparam("skus", expanding=True)), {"skus": terms}).mappings().all()
        missing = [term for term in terms if term.casefold() not in {row["sku"].casefold() for row in existing}]
        if missing:
            from .catalog_purchase_fresh import load
            fresh = hydrate(conn, db, user, load(conn, db, user, missing))
            fresh = [row for row in fresh if (not operator or row["operator"] == operator) and row["product_status"] != "老品"
                     and (product_ids is None or row["product_id"] in product_ids)]
            if fresh and first_purchase_status:
                from . import catalog_purchase_check as checks
                plans, orders = checks.read_facts(conn, fresh)
                fresh = [row for row in fresh if checks.first_state(plans, orders, (row["product_id"], row["local_sku"])) == first_purchase_status]
            if fresh:
                if total > 100:
                    raise HTTPException(503, "新品补源范围较大，请用完整SKU查询")
                all_rows = conn.execute(query, {**params, "length": 101, "offset": 0}).mappings().all()
                visible_rows = hydrate(conn, db, user, all_rows)
                if len(visible_rows) != len(all_rows) or operator and any(row["operator"] not in (None, operator) for row in visible_rows):
                    raise HTTPException(503, "商品归属在补源期间变化，请刷新后重新查询")
                combined = sorted(visible_rows + fresh, key=lambda row: row["product_id"], reverse=True)
                result, total = combined[(page-1)*page_size:page*page_size], len(combined)
    return result, total or 0
