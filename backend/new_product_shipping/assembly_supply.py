"""Read-only, unassembled combo supply backed by PP/PTP and signed PO lines.

PP quantity is sets; the PTP recipe is authoritative. One physical PO/item/wid
is registered once and referenced by every parent using it. The caller must
validate shared material constraints and existing child-plan reservations.
"""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json

from sqlalchemy import bindparam, inspect, text


_COLUMNS = {
    "erp_purchase_plans": {"plan_sn", "sku", "sid", "wid", "quantity_plan", "status", "is_combo"},
    "process_plan": {"ptp_id", "ptp_sn", "purchase_plan_sn", "sku", "status", "sync_time"},
    "process_plan_item": {"ptp_id", "sku", "product_name", "group_rate_count", "quantity_purchase_real", "purchase_order_sn"},
    "erp_purchase_order_items": {"order_sn", "item_id", "sku", "sid", "wid", "plan_sn", "relation_purchase_plan_json",
                                 "quantity_real", "quantity_entry", "quantity_return", "is_deleted", "source_is_delete", "ware_house_name"},
    "erp_purchase_orders": {"order_sn", "status", "sub_status"},
}
_LIMIT = 5000


def _integer(value, *, signed=False):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite() or number != number.to_integral_value() or (number < 0 and not signed):
            return None
        return int(number)
    except (ValueError, InvalidOperation):
        return None


def _strings(raw, *, orders=False):
    if raw is None or raw == "":
        return []
    try:
        value = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(value, list):
        return None
    result = []
    for item in value:
        name = item.get("order_sn") if orders and isinstance(item, dict) else item
        if not isinstance(name, str):
            return None
        if name.strip():
            result.append(name.strip())
    return sorted(set(result))


def _sync_valid(value):
    if isinstance(value, datetime):
        return True
    try:
        datetime.fromisoformat(str(value))
        return True
    except ValueError:
        return False


def _rows(conn, query, params, expanding):
    statement = text(query).bindparams(*(bindparam(name, expanding=True) for name in expanding))
    records = [dict(row) for row in conn.execute(statement, params).mappings()]
    return records if len(records) <= _LIMIT else None


def _empty(skus, wid, issues):
    return [{"sku": sku, "wid": str(wid or ""), "assembly_quantity": None, "status": "待核对", "issues": list(issues),
             "requires_assembly": True, "plans": [], "resource_keys": []} for sku in skus]


def material_resource_key(order_sn, item_id, wid):
    return json.dumps([str(wid or ""), str(order_sn), str(item_id)], separators=(",", ":"))


def _matching_sources(child, pp, source_by_sku, orders):
    return [row for row in source_by_sku[child["sku"]] if str(row["wid"] or "") == str(pp["wid"] or "")
            and (row["order_sn"] in orders if orders else (row["plan_sn"] == pp["plan_sn"]
                 or pp["plan_sn"] in (row["relations"] or [])))]


def _fully_entered(pp, ptps, by_ptp, source_by_sku, resources):
    
    
    
    if _integer(pp["status"], signed=True) != -2 or _integer(pp["is_combo"]) != 1 or not ptps:
        return False
    amount = _integer(pp["quantity_plan"])
    if amount is None:
        return False
    for ptp in ptps:
        children = by_ptp[ptp["ptp_id"]]
        if ptp["sku"] != pp["sku"] or not children:
            return False
        for child in children:
            rate, purchased = _integer(child["group_rate_count"]), _integer(child["quantity_purchase_real"])
            orders = _strings(child["purchase_order_sn"], orders=True)
            if not rate or not purchased or orders is None:
                return False
            rows = _matching_sources(child, pp, source_by_sku, orders)
            if not rows:
                return False
            entered_units = 0
            seen = set()
            for row in rows:
                key = row["resource_key"]
                if key in seen:
                    continue
                seen.add(key)
                if resources[key]["quantity"] is None:
                    return False
                count, entered, returned = (_integer(row[field]) for field in ("quantity_real", "quantity_entry", "quantity_return"))
                if entered < count - returned:
                    return False
                entered_units += entered
            if entered_units < amount * rate:
                return False
    return True


def _discovery_association(conn):
    if conn.dialect.name == "sqlite":
        direct = """EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(ci.purchase_order_sn)
            THEN ci.purchase_order_sn ELSE '[]' END) j WHERE
            CASE WHEN j.type='object' THEN json_extract(j.value,'$.order_sn') ELSE j.value END=i.order_sn)"""
        empty = "(ci.purchase_order_sn IS NULL OR ci.purchase_order_sn='' OR CASE WHEN json_valid(ci.purchase_order_sn) THEN json_array_length(ci.purchase_order_sn)=0 ELSE 0 END)"
        relation = """EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(i.relation_purchase_plan_json)
            THEN i.relation_purchase_plan_json ELSE '[]' END) r WHERE r.value=pp.plan_sn)"""
    else:
        direct = """CASE WHEN JSON_VALID(ci.purchase_order_sn) THEN
            (JSON_CONTAINS(ci.purchase_order_sn,JSON_OBJECT('order_sn',i.order_sn))
             OR JSON_CONTAINS(ci.purchase_order_sn,JSON_QUOTE(i.order_sn))) ELSE 0 END"""
        empty = "(ci.purchase_order_sn IS NULL OR ci.purchase_order_sn='' OR CASE WHEN JSON_VALID(ci.purchase_order_sn) THEN JSON_LENGTH(ci.purchase_order_sn)=0 ELSE 0 END)"
        relation = "CASE WHEN JSON_VALID(i.relation_purchase_plan_json) THEN JSON_CONTAINS(i.relation_purchase_plan_json,JSON_QUOTE(pp.plan_sn)) ELSE 0 END"
    return f"(({direct}) OR ({empty} AND (i.plan_sn=pp.plan_sn OR ({relation}))))"


def find_assembly_skus(conn, destination, *, required_wid=None):
    """Discover owned PP parents or the operator's explicitly public PP parents."""
    required = {"sku", "sid", "wid", "is_combo", "status"}
    schema = inspect(conn)
    columns = {column["name"] for column in schema.get_columns("erp_purchase_plans")} if schema.has_table("erp_purchase_plans") else set()
    missing = ["erp_purchase_plans." + field for field in sorted(required - columns)]
    if missing:
        return {"available": False, "skus": [], "schema_issues": missing}
    for table in ("process_plan", "process_plan_item", "erp_purchase_order_items", "erp_purchase_orders"):
        columns_for_table = {column["name"] for column in schema.get_columns(table)} if schema.has_table(table) else set()
        missing.extend(f"{table}.{field}" for field in sorted(_COLUMNS[table] - columns_for_table))
    if missing:
        return {"available": False, "skus": [], "schema_issues": missing}
    sid, operator = str(destination.get("sid") or "").strip(), str(destination.get("operator") or "").strip()
    if not sid:
        raise ValueError("An authorized destination SID is required")
    public = []
    if "creator_real_name" in columns:
        public.append("(pp.creator_real_name=:operator AND :operator<>'')")
    if schema.has_table("listing") and {"sid", "local_sku", "is_delete"} <= {column["name"] for column in schema.get_columns("listing")}:
        public.append("EXISTS (SELECT 1 FROM listing l WHERE l.sid=:sid AND l.local_sku=pp.sku AND l.is_delete='0')")
    if schema.has_table("productList") and {"sku", "product_developer"} <= {column["name"] for column in schema.get_columns("productList")}:
        public.append("EXISTS (SELECT 1 FROM productList p WHERE p.sku=pp.sku AND p.product_developer=:operator AND :operator<>'')")
    public_scope = " OR ".join(public) or "1=0"
    warehouse_filter = "AND pp.wid=:wid" if required_wid is not None else ""
    association = _discovery_association(conn)
    rows = _rows(conn, f"""SELECT /*+ MAX_EXECUTION_TIME(8000) */ DISTINCT pp.sku FROM erp_purchase_plans pp
        JOIN process_plan pt ON pt.purchase_plan_sn=pp.plan_sn AND pt.sku=pp.sku
        JOIN process_plan_item ci ON ci.ptp_id=pt.ptp_id
        JOIN erp_purchase_order_items i ON i.sku=ci.sku AND i.wid=pp.wid
        LEFT JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
        WHERE pp.is_combo=1 AND pp.status IN (-2,2) AND pp.sku IS NOT NULL AND pp.sku<>''
          AND (pp.sid=:sid OR ((pp.sid IS NULL OR pp.sid IN ('','0')) AND ({public_scope})))
          AND pt.status IN (1,2,3) AND (i.sid=:sid OR COALESCE(i.sid,'0') IN ('','0')) AND {association}
          AND (i.is_deleted=0 OR i.is_deleted IS NULL) AND COALESCE(i.source_is_delete,0)=0
          AND (o.status IS NULL OR o.status<>-1) AND COALESCE(o.sub_status,0)<>7
          AND (i.quantity_entry=0 OR i.quantity_entry IS NULL)
          AND (i.quantity_real>i.quantity_return OR i.quantity_real IS NULL OR i.quantity_return IS NULL)
          {warehouse_filter} ORDER BY pp.sku LIMIT 501""",
        {"sid": sid, "operator": operator, "wid": str(required_wid)}, [])
    if rows is None or len(rows) > 500:
        return {"available": False, "skus": [], "schema_issues": ["assembly_parent_limit_exceeded"]}
    return {"available": True, "skus": [row["sku"] for row in rows], "schema_issues": []}


def load_assembly_supply(conn, destination, skus, signed_loader, *, required_wid=None):
    """Return supply/constraints without changing ERP or confirming assembly.

    Destination and parent SKU authorization belongs to the caller. This module
    additionally limits PP and child PO ownership to that SID or public stock,
    and never combines materials across warehouses. Database faults propagate.
    """
    if isinstance(skus, str):
        raise ValueError("skus must be a sequence")
    skus = sorted({str(sku).strip() for sku in skus if sku is not None and str(sku).strip()})
    if len(skus) > 500:
        raise ValueError("At most 500 parent SKUs may be queried")
    result = {"available": True, "status": "available", "schema_issues": [], "items": [], "resources": [], "pending_rows": []}
    if not skus:
        return result
    sid = str(destination.get("sid") or "").strip()
    if not sid:
        raise ValueError("An authorized destination SID is required")
    schema = inspect(conn)
    missing = []
    for table, required in _COLUMNS.items():
        columns = {column["name"] for column in schema.get_columns(table)} if schema.has_table(table) else set()
        missing.extend(f"{table}.{field}" for field in sorted(required - columns))
    def unavailable(issues):
        return dict(result, available=False, status="unavailable", schema_issues=issues,
                    items=_empty(skus, required_wid, ["组合品来源暂不可核实：" + ", ".join(issues)]))
    if missing:
        return unavailable(missing)
    warehouse_filter = "AND wid=:wid" if required_wid is not None else ""
    purchases = _rows(conn, f"""SELECT /*+ MAX_EXECUTION_TIME(8000) */ plan_sn,sku,sid,wid,quantity_plan,status,is_combo
        FROM erp_purchase_plans WHERE sku IN :skus AND (sid=:sid OR sid IS NULL OR sid IN ('','0'))
          AND (is_combo=1 OR is_combo IS NULL) AND (status IS NULL OR status<>-3) {warehouse_filter}
        ORDER BY plan_sn LIMIT 5001""", {"sid": sid, "skus": skus, "wid": str(required_wid)}, ["skus"])
    if purchases is None:
        return unavailable(["purchase_plan_row_limit_exceeded"])
    if not purchases:
        result["items"] = _empty(skus, required_wid, ["未找到当前店铺或公共组合品采购计划"])
        return result
    plans = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ ptp_id,ptp_sn,purchase_plan_sn,sku,status,sync_time
        FROM process_plan WHERE purchase_plan_sn IN :plans ORDER BY ptp_sn LIMIT 5001""",
        {"plans": sorted({row["plan_sn"] for row in purchases})}, ["plans"])
    if plans is None:
        return unavailable(["process_plan_row_limit_exceeded"])
    children = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ ptp_id,sku,product_name,group_rate_count,
        quantity_purchase_real,purchase_order_sn FROM process_plan_item WHERE ptp_id IN :ids
        ORDER BY ptp_id,sku LIMIT 5001""", {"ids": sorted({row["ptp_id"] for row in plans}, key=str)}, ["ids"]) if plans else []
    if children is None:
        return unavailable(["process_item_row_limit_exceeded"])
    child_skus = sorted({row["sku"] for row in children if row["sku"]})
    warehouse_filter = "AND i.wid=:wid" if required_wid is not None else ""
    source_rows = _rows(conn, f"""SELECT /*+ MAX_EXECUTION_TIME(8000) */ i.order_sn,i.item_id,i.sku,i.sid,i.wid,
        i.plan_sn,i.relation_purchase_plan_json,i.quantity_real,i.quantity_entry,i.quantity_return,
        i.is_deleted,i.source_is_delete,i.ware_house_name,o.status AS order_status,o.sub_status
        FROM erp_purchase_order_items i LEFT JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
        WHERE i.sku IN :skus AND (i.sid=:sid OR COALESCE(i.sid,'0') IN ('','0')) {warehouse_filter}
        ORDER BY i.order_sn,i.item_id LIMIT 5001""",
        {"sid": sid, "skus": child_skus, "wid": str(required_wid)}, ["skus"]) if child_skus else []
    if source_rows is None:
        return unavailable(["child_purchase_row_limit_exceeded"])
    by_pp, by_ptp, linked_sources = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in plans:
        by_pp[row["purchase_plan_sn"]].append(row)
    for row in children:
        by_ptp[row["ptp_id"]].append(row)
    for row in source_rows:
        row["relations"] = _strings(row["relation_purchase_plan_json"])
        linked_sources[row["sku"]].append(row)
    order_sns = set()
    for pp in purchases:
        for ptp in by_pp[pp["plan_sn"]]:
            for child in by_ptp[ptp["ptp_id"]]:
                orders = _strings(child["purchase_order_sn"], orders=True)
                order_sns.update(str(row["order_sn"]).strip() for row in _matching_sources(child, pp, linked_sources, orders)
                                 if row["order_sn"] and str(row["order_sn"]).strip())
    order_sns = sorted(order_sns)
    signed = signed_loader(order_sns) if signed_loader and order_sns else {}
    resources, source_by_sku = {}, defaultdict(list)
    for row in source_rows:
        resource_id = material_resource_key(row["order_sn"], row["item_id"], row["wid"])
        count, entered, returned = (_integer(row[field]) for field in ("quantity_real", "quantity_entry", "quantity_return"))
        issues = []
        if not row["order_sn"] or _integer(row["item_id"]) in {None, 0} or not row["wid"]:
            issues.append("子件采购行身份或仓库待核")
        status, sub_status = _integer(row["order_status"], signed=True), _integer(row["sub_status"], signed=True)
        deleted = _integer(row["is_deleted"])
        source_deleted = _integer(row["source_is_delete"])
        if deleted != 0 or source_deleted != 0:
            issues.append("采购行删除或删除状态待核")
        if status not in {2, 9} or sub_status is None or sub_status == 7:
            issues.append("采购单作废或状态待核")
        if count is None or entered is None or returned is None or returned > count:
            issues.append("子件采购数量待核")
        if issues:
            capacity = None
        else:
            capacity = count - returned if entered == 0 and row["order_sn"] in signed else 0
        resource = {"key": resource_id, "order_sn": str(row["order_sn"]), "item_id": str(row["item_id"]),
                    "sku": row["sku"], "wid": str(row["wid"] or ""), "sid": str(row["sid"] or "0"),
                    "quantity": capacity, "public": str(row["sid"] or "0") in {"", "0"},
                    "evidence": signed.get(row["order_sn"]), "issues": issues,
                    "partially_entered": entered is not None and entered > 0}
        if resource_id in resources and resources[resource_id] != resource:
            resources[resource_id]["quantity"] = None
            resources[resource_id]["issues"] = ["同采购行来源冲突"]
        else:
            resources.setdefault(resource_id, resource)
        row["resource_key"] = resource_id
        source_by_sku[row["sku"]].append(row)
    grouped = defaultdict(list)
    pending_rows = {}
    pp_counts = defaultdict(int)
    for pp in purchases:
        pp_counts[pp["plan_sn"]] += 1
    for pp in purchases:
        issues, candidates = [], []
        all_ptps = by_pp[pp["plan_sn"]]
        ptps = [ptp for ptp in all_ptps if _integer(ptp["status"]) != 4]
        if _fully_entered(pp, ptps or all_ptps, by_ptp, source_by_sku, resources):
            continue
        amount = _integer(pp["quantity_plan"])
        if amount is None or not pp["wid"] or _integer(pp["is_combo"]) != 1 or _integer(pp["status"], signed=True) not in {-2, 2}:
            issues.append("组合品采购计划状态、仓库或套数待核")
        if pp_counts[pp["plan_sn"]] != 1:
            issues.append("采购计划编号重复，套数待核")
        if not ptps:
            issues.append("缺加工计划，可能尚未完成T+1同步")
        recipes = set()
        for ptp in ptps:
            materials, material_issues = [], []
            rows = by_ptp[ptp["ptp_id"]]
            ptp_valid = ptp["sku"] == pp["sku"] and _integer(ptp["status"]) in {1, 2, 3} and _sync_valid(ptp["sync_time"]) and bool(rows)
            if not ptp_valid:
                material_issues.append("加工计划归属、状态、同步时间或配方待核")
            seen = set()
            for child in rows:
                rate = _integer(child["group_rate_count"])
                purchased = _integer(child["quantity_purchase_real"])
                orders = _strings(child["purchase_order_sn"], orders=True)
                child_issues = []
                if not child["sku"] or child["sku"] in seen or not rate or purchased is None or orders is None:
                    child_issues.append("子件配方、配比或采购关联待核")
                seen.add(child["sku"])
                if purchased == 0:
                    child_issues.append("库存型子件需要另行核实库存来源")
                keys = set()
                for source in _matching_sources(child, pp, source_by_sku, orders):
                    keys.add(source["resource_key"])
                    resource = resources[source["resource_key"]]
                    if (not issues and ptp_valid and not child_issues and resource["quantity"] is not None
                            and _integer(source["quantity_entry"]) == 0
                            and _integer(source["quantity_real"]) > _integer(source["quantity_return"])):
                        pending_rows[(pp["sku"], source["resource_key"])] = {
                            **{field: source[field] for field in ("order_sn", "item_id", "wid", "ware_house_name",
                                "quantity_real", "quantity_entry", "quantity_return")},
                            "sku": pp["sku"], "child_sku": child["sku"], "plan_sn": pp["plan_sn"]}
                if not keys:
                    child_issues.append("未找到同仓已关联的子件采购行")
                unknown_quantity = any(resources[key]["quantity"] is None for key in keys)
                if unknown_quantity:
                    child_issues.append("子件采购来源数量或状态待核")
                units = None if unknown_quantity or not keys else sum(resources[key]["quantity"] for key in keys)
                materials.append({"sku": child["sku"], "rate": rate, "resource_keys": sorted(keys),
                                  "signed_quantity": units, "status": "待核对" if child_issues else "已核采购来源", "issues": child_issues})
                material_issues.extend(child_issues)
            recipes.add(tuple(sorted((str(item["sku"]), str(item["rate"])) for item in materials)))
            candidates.append({"plan_sn": pp["plan_sn"], "pp_quantity": amount, "ptp_id": str(ptp["ptp_id"]),
                               "ptp_sn": ptp["ptp_sn"], "ptp_status": ptp["status"],
                               "sync_time": ptp["sync_time"].isoformat() if hasattr(ptp["sync_time"], "isoformat") else ptp["sync_time"],
                               "max_sets": None if issues or material_issues else min([amount] + [item["signed_quantity"] // item["rate"] for item in materials]),
                               "materials": materials, "issues": material_issues})
        if len(recipes) > 1:
            issues.append("同采购计划的多个加工计划配方不一致")
        grouped[(pp["sku"], str(pp["wid"] or ""))].append({"amount": amount, "plans": candidates, "issues": issues})
    for (sku, wid), pp_groups in sorted(grouped.items()):
        all_plans = [plan for group in pp_groups for plan in group["plans"]]
        issues = sorted({issue for group in pp_groups for issue in group["issues"]}
                        | {issue for plan in all_plans for issue in plan["issues"]})
        capacity = {key: resource["quantity"] or 0 for key, resource in resources.items()}
        total = 0
        if not issues:
            for group in pp_groups:
                
                quota = group["amount"]
                for plan in group["plans"]:
                    possible = min([quota] + [sum(capacity[key] for key in item["resource_keys"]) // item["rate"] for item in plan["materials"]])
                    total += possible
                    quota -= possible
                    for item in plan["materials"]:
                        needed = possible * item["rate"]
                        for key in item["resource_keys"]:
                            used = min(needed, capacity[key])
                            capacity[key] -= used
                            needed -= used
        result["items"].append({"sku": sku, "wid": wid, "assembly_quantity": None if issues else total,
                                "status": "待核对" if issues else ("待组装" if total else "子件不足"), "issues": issues,
                                "requires_assembly": True, "plans": all_plans,
                                "resource_keys": sorted({key for plan in all_plans for item in plan["materials"] for key in item["resource_keys"]})})
    found = {item["sku"] for item in result["items"]}
    result["items"].extend(_empty(sorted(set(skus) - found), required_wid, ["未找到当前店铺或公共组合品采购计划"]))
    referenced = {key for item in result["items"] for key in item["resource_keys"]}
    result["resources"] = [resources[key] for key in sorted(referenced)]
    result["pending_rows"] = [pending_rows[key] for key in sorted(pending_rows)]
    return result
