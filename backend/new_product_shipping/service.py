"""Read-only allocation. Exporting a draft never reserves stock."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
import unicodedata

from fastapi import HTTPException
from sqlalchemy import bindparam, text

from .qc_status import cargo_measure
from listing.constants import business_line_filter_sql, is_puhuo_sku


def attach_product_types(conn, items):
    """Use the last nonblank historical shipping classification for each SKU."""
    skus = sorted({str(item["sku"]).strip() for item in items})
    if not skus:
        return items
    query = text("""
        SELECT sku_code, product_type FROM (
            SELECT sku_code, product_type,
                   ROW_NUMBER() OVER (PARTITION BY sku_code
                       ORDER BY delivery_date DESC, serial_number DESC, product_type DESC) AS latest
              FROM sku_details
             WHERE sku_code IN :skus AND product_type IS NOT NULL AND TRIM(product_type) <> ''
        ) history WHERE latest=1
    """).bindparams(bindparam("skus", expanding=True))
    types = {str(row["sku_code"]).strip().upper(): str(row["product_type"]).strip()
             for row in conn.execute(query, {"skus": skus}).mappings()}
    for item in items:
        item["product_type"] = types.get(str(item["sku"]).strip().upper()) or "普通"
    return items


_COLORS = ("玫红色", "卡其色", "黑色", "白色", "灰色", "红色", "蓝色", "绿色", "黄色", "粉色", "紫色",
           "橙色", "棕色", "咖色", "米色", "金色", "银色", "杏色", "透明")
_COLOR = "(?:" + "|".join(sorted(_COLORS, key=len, reverse=True)) + ")"
_COLOR_RUN = re.compile(_COLOR + r"(?:\s*[+＋/、,，]\s*" + _COLOR + r")*")
_PACK_PREFIX = re.compile(r"^[1-9]\d*\s*(?:(?:pcs?|pieces?|pairs?)(?=\s|[\u4e00-\u9fff])|[件个只片条双套张]装?|包装)\s*", re.IGNORECASE)

_ENVELOPE_KIT = re.compile(r"^(?:[白红绿蓝黑灰粉紫黄橙]+)?(?:麻织纹|鎏金)?信封信纸套装(?:\([^()]*\))?$")

_CONFIRMED_SKU_NAMES = {
    "DEMO-SKU-a4ac3501": "夹子", "DEMO-SKU-d14e1c85": "隔离圈",
    "DEMO-SKU-4757391a": "包", "DEMO-SKU-76afeaa9": "包",
    "DEMO-SKU-e9367643": "夹子", "DEMO-SKU-dcf019b1": "农机配件",
    "DEMO-SKU-bad34d2c": "蝴蝶结", "DEMO-SKU-923bed25": "围裙",
}


def channel_price_refs(profiles, shops):
    """Historical paid freight per billed kg for countries in the authorized shop list."""
    from product_lifecycle.services.logistics_geo import parse_channel

    countries = {code for shop in shops for suffix, code in (
        ("-UK", "英国"), ("-DE", "德国"), ("-AU", "澳洲"),
        ("-CA", "加拿大"), ("-FR", "法国"), ("-RO", "罗马尼亚"))
        if str(shop.get("name") or "").upper().endswith(suffix)}
    result = []
    for profile in profiles:
        country = parse_channel(profile.get("channel"))["country"]
        price = profile.get("cost_per_kg")
        if country not in countries or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
            continue
        result.append({"country": country, "carrier": profile["carrier"],
                       "channel": profile["channel"], "cost_per_kg": price,
                       "shipments": profile["shipments"]})
    return sorted(result, key=lambda row: (row["country"], row["carrier"], row["channel"]))


def suggest_variant_groups(rows):
    """Apply confirmed categories, strip pack counts and group matching color variants."""
    grouped = defaultdict(list)
    for row in rows:
        confirmed = _CONFIRMED_SKU_NAMES.get(str(row["sku"]).strip().upper())
        if confirmed:
            row["product_group"] = confirmed
            row["auto_grouped"] = True
            continue
        name = unicodedata.normalize("NFKC", str(row["product_name"] or "")).strip()
        stripped_name = _PACK_PREFIX.sub("", name)
        if _ENVELOPE_KIT.fullmatch(re.sub(r"\s+", "", stripped_name)):
            row["product_group"] = "信封"
            row["auto_grouped"] = True
            continue
        if stripped_name != name:
            row["product_group"] = stripped_name
            row["auto_grouped"] = True
        base = _COLOR_RUN.sub("", _PACK_PREFIX.sub("", name))
        base = re.sub(r"[()（）]\s*[()（）]", "", base)
        base = re.sub(r"\s+", "", base).strip(" +＋/、,，-—")
        if base:
            grouped[(row["operator"], row["sid"], row["wid"], base.casefold())].append(
                (row, name, base, bool(_COLOR_RUN.search(name) or _PACK_PREFIX.match(name))))
    for variants in grouped.values():
        if (len({row["sku"] for row, _, _, _ in variants}) < 2
                or len({name for _, name, _, _ in variants}) < 2
                or not any(has_variant for _, _, _, has_variant in variants)):
            continue
        group_name = variants[0][2]
        for row, _, _, _ in variants:
            row["product_group"] = group_name
            row["auto_grouped"] = True
    return rows


def quantity(value):
    try:
        number = Decimal(str(value))
        return int(number) if number.is_finite() and number >= 0 and number == int(number) else None
    except (ValueError, TypeError, InvalidOperation):
        return None


def warehouse_stock(entries, sid, fnsku):
    """One SKU/warehouse: sum compatible shop/public pools, prefer shop metadata."""
    public, public_labeled, owned, seen, products = 0, 0, 0, set(), set()
    warehouse = ""
    unknown_owners = set()
    unknown = dict(available=None, public_available=None, owned_available=None,
                   public_unlabeled_available=None, public_labeled_available=None, warehouse="")
    for entry in sorted(entries, key=lambda entry: str(entry.get("seller_id") or "").strip() != sid):
        owner = str(entry.get("seller_id") or "").strip() or "0"
        label = str(entry.get("fnsku") or "").strip()
        if owner not in {"0", sid} or (label and label != fnsku):
            continue
        warehouse = warehouse or str(entry.get("cangku_name") or "").strip()
        unknown["warehouse"] = warehouse
        product = str(entry.get("product_id") or "").strip()
        identity = (product, owner, label)
        count = quantity(entry["product_valid_num"])
        if not product or identity in seen:
            return unknown
        seen.add(identity)
        products.add(product)
        if len(products) > 1:
            return unknown
        if count is None:
            unknown_owners.add(owner)
            continue
        if owner == "0":
            if label:
                public_labeled += count
            else:
                public += count
        else:
            owned += count
    public_total = public + public_labeled
    if "0" in unknown_owners:
        public_total, public, public_labeled = None, None, None
    if sid in unknown_owners:
        owned = None
    available = (owned or 0) + (public_total or 0)
    if available == 0 and (owned is None or public_total is None):
        available = None
    return dict(available=available, public_available=public_total,
                owned_available=owned, public_unlabeled_available=public,
                public_labeled_available=public_labeled, warehouse=warehouse)


def unit_weight_grams(value):
    """productList stores a per-product gross weight in grams."""
    try:
        weight = Decimal(str(value))
        grams = float(weight) if weight.is_finite() and weight > 0 else None
        return grams if grams is not None and math.isfinite(grams) else None
    except (ValueError, TypeError, InvalidOperation, OverflowError):
        return None


def _grade_status(grade):
    value = str(grade or "").strip().upper()
    if value == "NEW" or value in {"新A", "新B", "新C", "新D"}:
        return "新品"
    if value in {"S", "A", "B", "C", "D"}:
        return "老品"
    return "待核对"


def load_product_images(conn, skus):
    """Read catalogue thumbnails separately from product identity and stock checks."""
    if not skus:
        return {}
    query = text("""SELECT sku, MAX(NULLIF(TRIM(pic_url), '')) AS image_url
                    FROM productlist WHERE sku IN :skus GROUP BY sku""").bindparams(
                        bindparam("skus", expanding=True))
    return {row["sku"]: row["image_url"] or ""
            for row in conn.execute(query, {"skus": skus}).mappings()}


def load_product_grades(conn, skus):
    """Current product-management grade, scoped by shop SID and local SKU."""
    if not skus:
        return {}
    query = text("""SELECT sid, local_sku, grade, snapshot_date
                    FROM puhuo_listing_grade_snapshot
                    WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM puhuo_listing_grade_snapshot)
                      AND local_sku IN :skus""").bindparams(bindparam("skus", expanding=True))
    grades = defaultdict(set)
    for row in conn.execute(query, {"skus": skus}).mappings():
        grades[(str(row["sid"]), row["local_sku"])].add(str(row["grade"] or "").strip())
    return grades


def product_status(sid, sku, grades, global_tags):
    matched = {grade for grade in grades.get((sid, sku), set()) if grade} if sid else set()
    if matched:
        grade = next(iter(matched)) if len(matched) == 1 else ""
        return _grade_status(grade), grade, "产品管理等级快照" if grade else "等级冲突"
    try:
        tags = json.loads(global_tags) if isinstance(global_tags, str) else global_tags
    except (TypeError, ValueError):
        tags = None
    names = {str(tag.get("tag_name") or "").strip().upper() for tag in tags or [] if isinstance(tag, dict)} if isinstance(tags, list) else set()
    grade_tags = names & {"NEW", "新A", "新B", "新C", "新D", "S", "A", "B", "C", "D"}
    if len(grade_tags) == 1:
        grade = next(iter(grade_tags))
        return _grade_status(grade), grade, "领星产品标签"
    return ("新品", "", "未设置产品等级，默认新品") if not grade_tags else ("待核对", "", "产品等级标签冲突")


def row_key(row):
    return hashlib.sha256(json.dumps([row[k] for k in ("sid", "sku", "wid", "msku", "asin", "fnsku")], ensure_ascii=False).encode()).hexdigest()


_WAREHOUSE_TASKS_SQL = """CASE WHEN UPPER(sp.status) = 'PENDING'
    AND TRIM(sp.current_node) IN ('提交发票附件', '仓库物流审批') AND JSON_VALID(sp.raw_data)
    THEN JSON_EXTRACT(sp.raw_data, '$.data.task_list') ELSE NULL END AS warehouse_tasks"""


def warehouse_prepared(plan):
    if str(plan.get("current_node") or "").strip() not in {"提交发票附件", "仓库物流审批"}:
        return False
    tasks = plan.get("warehouse_tasks")
    if isinstance(tasks, str):
        try:
            tasks = json.loads(tasks)
        except (ValueError, TypeError):
            return False
    if not isinstance(tasks, list):
        return False
    approved = {str(task.get("node_name") or "").strip() for task in tasks
                if isinstance(task, dict) and str(task.get("status") or "").upper() == "APPROVED"}
    return {"仓库配货审批", "仓库打包审批"} <= approved


def pending_reservation(plan):
    """Protect unprepared plans; warehouse-processed stock is already outside net availability."""
    status = str(plan["status"] or "").upper()
    if status == "APPROVED":
        return 0
    if status != "PENDING":
        return None
    planned = quantity(plan["plan_quantity"])
    
    
    if str(plan.get("current_node") or "").strip() in {"提交发票附件", "仓库物流审批"}:
        actual = quantity(plan.get("actual_quantity"))
        if planned is None or actual is None:
            return None
        if actual > 0 and warehouse_prepared(plan):
            return 0
    return planned


def first_shipment_status(plans):
    """All shop/SKU history: only a completed positive actual count confirms shipment."""
    if plans is None:
        return "首发待核"
    uncertain = False
    for plan in plans:
        status = str(plan.get("status") or "").strip().upper()
        if status in {"PENDING", "CANCELED", "REJECTED"}:
            continue
        ended = plan.get("end_time")
        if isinstance(ended, str):
            try:
                ended = datetime.fromisoformat(ended.strip())
            except ValueError:
                ended = None
        actual = quantity(plan.get("actual_quantity"))
        if status != "APPROVED" or not isinstance(ended, date) or actual is None:
            uncertain = True
        elif actual > 0:
            return "已首发"
    return "首发待核" if uncertain else "待首发"


def recent_plan(plan, today=None):
    """Show recent unfinished plans, excluding explicitly completed workflows."""
    status = str(plan["status"] or "").upper()
    if status in {"CANCELED", "REJECTED"} or (status == "APPROVED" and str(plan.get("end_time") or "").strip()):
        return False
    submitted = plan.get("start_time") or plan.get("delivery_date")
    if not submitted:
        return False
    if isinstance(submitted, str):
        try:
            submitted = datetime.fromisoformat(submitted).date()
        except ValueError:
            return False
    elif isinstance(submitted, datetime):
        submitted = submitted.date()
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    return today - timedelta(days=45) <= submitted <= today


def plan_evidence(plans):
    labels = {"PENDING": "待处理", "APPROVED": "已审批（流程未完成）"}
    result = []
    for plan in plans:
        if not recent_plan(plan):
            continue
        status = str(plan["status"] or "").upper()
        result.append(dict(serial_number=str(plan["serial_number"] or ""),
                           status=labels.get(status, "状态待核对"),
                           plan_quantity=quantity(plan["plan_quantity"]),
                           actual_quantity=quantity(plan["actual_quantity"]),
                           current_node=str(plan.get("current_node") or "").strip(),
                           counted_quantity=pending_reservation(plan),
                           reservation_note=("仓库已配货、打包，不再重复扣减可发量" if status == "PENDING"
                                             and pending_reservation(plan) == 0
                                             and (quantity(plan["actual_quantity"]) or 0) > 0
                                             and warehouse_prepared(plan) else "")))
    return sorted(result, key=lambda item: item["serial_number"], reverse=True)


def signed_pending_quantity(row):
    """Use the stock tool's current receive balance when supplied; legacy assembly inputs stay compatible."""
    purchased, entered, returned = (quantity(row[field]) for field in
                                    ("quantity_real", "quantity_entry", "quantity_return"))
    if None in (purchased, entered, returned):
        return 0
    if "stock_pending_quantity" in row:
        from stock_check.core.stock_query import OPEN_ORDER
        if row.get("stock_order_status") != OPEN_ORDER:
            return 0
        pending = quantity(row["stock_pending_quantity"])
        return pending if pending is not None and 0 <= pending <= max(0, purchased - entered - returned) else 0
    return max(0, purchased - returned) if entered == 0 else 0


def signed_unentered(purchases, signed_orders):
    """Verified signed pending PO balances, deduplicated by physical purchase line."""
    seen, total = set(), 0
    for row in purchases:
        key = (row["order_sn"], row["item_id"])
        if key in seen or row["order_sn"] not in signed_orders:
            continue
        seen.add(key)
        total += signed_pending_quantity(row)
    return total


def signed_resources(purchases, signed_orders):
    """Physical signed PO lines, shared with unassembled combo constraints."""
    resources = {}
    for row in purchases:
        pending = signed_pending_quantity(row)
        if row["order_sn"] not in signed_orders or not pending:
            continue
        wid = str(row["wid"] or "")
        key = json.dumps([wid, str(row["order_sn"]), str(row["item_id"])], separators=(",", ":"))
        resources[key] = dict(key=key, sku=row["sku"], wid=wid, sid=str(row["sid"] or "0"),
                              public=str(row["sid"] or "0") in {"", "0"},
                              order_sn=row["order_sn"], item_id=str(row["item_id"]),
                              quantity=pending, evidence=signed_orders[row["order_sn"]])
    return list(resources.values())


def attach_assembly_supply(conn, rows, signed_loader, *, destinations=None):
    """Add verified unassembled sets without changing finished-stock evidence."""
    if not any(row.get("is_combo") for row in rows):
        return rows
    from .assembly_supply import load_assembly_supply
    from .assembly_guards import protect_assembly_resources

    grouped = defaultdict(list)
    for row in rows:
        grouped[(row["sid"], row["shop"], row["operator"])].append(row)
    for (sid, shop, operator), candidates in grouped.items():
        parents = sorted({row["sku"] for row in candidates if row.get("is_combo")})
        if not parents:
            continue
        destination = (destinations or {}).get(sid) or dict(sid=sid, name=shop, operator=operator)
        supply = load_assembly_supply(conn, destination, parents, signed_loader,
                                      required_wid=destination_warehouse(destination))
        supply = protect_assembly_resources(conn, supply, destination)
        items = {(item["sku"], item["wid"]): item for item in supply["items"]}
        resources = {resource["key"]: resource for resource in supply["resources"]}
        
        
        for item in supply["items"]:
            if not item["wid"] or any(row["sku"] == item["sku"] and str(row["wid"]) == item["wid"] for row in candidates):
                continue
            prototype = next((row for row in candidates if row["sku"] == item["sku"]), None)
            if prototype is None:
                continue
            row = {**prototype, "wid": item["wid"], "warehouse": next((source["ware_house_name"] for source in
                   supply.get("pending_rows", []) if source["sku"] == item["sku"] and str(source["wid"]) == item["wid"]
                   and source.get("ware_house_name")), item["wid"])}
            row.update(available=0, entered_quantity=0, entered_orders=[], signed_available=0,
                       signed_orders=[], signed_evidence=[], signed_resources=[], signed_public_available=0,
                       owned_available=0, public_available=0, public_unlabeled_available=0, public_labeled_available=0,
                       allocation_available=0, allocation_signed_available=0,
                       cross_shop_pending_reserved=0, cross_shop_issue="")
            row["key"] = row_key(row)
            candidates.append(row)
            rows.append(row)
        for placeholder in list(candidates):
            if not placeholder["wid"] and any(row["sku"] == placeholder["sku"] and row["wid"] for row in candidates):
                candidates.remove(placeholder)
                rows.remove(placeholder)
        for row in candidates:
            if not row.get("is_combo"):
                continue
            item = items.get((row["sku"], str(row["wid"]))) or items.get((row["sku"], "")) or {}
            row.update(assembly_available=item.get("assembly_quantity"),
                       assembly_status=item.get("status", "待核对"),
                       assembly_note="；".join(item.get("issues", [])) or (
                           "子件已核签收可配套，待仓库组装；装箱前核实实物。" if item.get("assembly_quantity") else
                           "子件未齐或签收尚未核实；继续核查采购物流，不计入可配套数量。"),
                       assembly_evidence=item.get("plans", []),
                       assembly_resources=[resources[key] for key in item.get("resource_keys", []) if key in resources],
                       assembly_reservations=item.get("reservations", supply.get("reservations", [])))
            linked = [source for source in supply.get("pending_rows", [])
                      if source["sku"] == row["sku"] and str(source["wid"]) == str(row["wid"])]
            if linked:
                verified = {resource["order_sn"]: resource["evidence"] for resource in supply["resources"] if resource.get("evidence")}
                checks = purchase_check(linked, verified)
                row.update(signed_pending_verification_quantity=checks["signed_pending_verification_quantity"],
                           signed_pending_verification_orders=checks["signed_pending_verification_orders"])
            row["purchase_orders"] = sorted(set(row.get("purchase_orders", [])) | {source["order_sn"] for source in linked})
            row["purchase_plans"] = sorted(set(row.get("purchase_plans", [])) | {plan["plan_sn"] for plan in row["assembly_evidence"]})
        by_sku = defaultdict(list)
        for row in candidates:
            by_sku[row["sku"]].append(row)
        recoverable = {"可发货", "无仓库可用库存", "待组装或待入库", "待处理计划已占用可发量",
                       "近期待处理计划已占用可发量", "跨店未执行计划已占用公共可发量"}
        for same_sku in by_sku.values():
            if not same_sku[0].get("is_combo"):
                continue
            bases = [row.get("allocation_available", row["available"]) for row in same_sku]
            reserved = same_sku[0].get("pending_reserved")
            remaining = None if None in bases or reserved is None else max(0, sum(bases)
                + sum(row.get("assembly_available") or 0 for row in same_sku) - reserved)
            if remaining is not None and not same_sku[0].get("manual"):
                demand = same_sku[0].get("demand")
                remaining = min(remaining, demand) if demand is not None else None
            for row, base in zip(same_sku, bases):
                row["remaining"] = remaining
                if row["status"] not in recoverable:
                    continue
                capacity = None if base is None else base + (row.get("assembly_available") or 0)
                if remaining is None:
                    row["quantity"] = row["max_quantity"] = 0
                elif remaining and capacity:
                    row["status"] = "可发货"
                    row["quantity"] = row["max_quantity"] = min(capacity, remaining)
                else:
                    row["quantity"] = row["max_quantity"] = 0
                    row["status"] = "待处理计划已占用可发量" if reserved else (
                        "组合子件来源待核对" if row.get("assembly_available") is None else "待子件到齐或成品入库")
    return rows


def entered_purchase_units(purchases):
    """Historical warehouse entries; informational only, never added to live stock."""
    seen, total = set(), 0
    for row in purchases:
        key = (row["order_sn"], row["item_id"])
        if key in seen:
            continue
        seen.add(key)
        total += quantity(row["quantity_entry"]) or 0
    return total


def purchase_check(purchases, signed_orders):
    """Unentered PO quantities are evidence to check, never additional draft supply."""
    seen, pending, unverified = set(), 0, 0
    pending_orders, unverified_orders = set(), set()
    for row in purchases:
        key = (row["order_sn"], row["item_id"])
        if key in seen:
            continue
        seen.add(key)
        purchased, entered, returned = (quantity(row[field]) for field in
                                        ("quantity_real", "quantity_entry", "quantity_return"))
        if None in (purchased, entered, returned):
            pending = None
            pending_orders.add(row["order_sn"])
            if row["order_sn"] not in signed_orders and entered in (0, None):
                unverified = None
                unverified_orders.add(row["order_sn"])
            continue
        balance = max(0, purchased - entered - returned)
        if not balance:
            continue
        pending_orders.add(row["order_sn"])
        if pending is not None:
            pending += balance
        if entered == 0 and row["order_sn"] not in signed_orders:
            unverified_orders.add(row["order_sn"])
            if unverified is not None:
                unverified += balance
    return dict(purchase_unentered_quantity=pending, purchase_unentered_orders=sorted(pending_orders),
                signed_pending_verification_quantity=unverified,
                signed_pending_verification_orders=sorted(unverified_orders))


def load_filter_options(conn, sids, operators, *, include_department=False):
    if sids == [] or operators == []:
        return {"operators": [], "shops": []}
    query = text("SELECT sid, Shop_Name, Merchandising, Marketing_Team, wid FROM amz_shop_list WHERE sid IS NOT NULL"
                 " AND (Store_status IS NULL OR Store_status LIKE '%正常%')"
                 + (" AND sid IN :sids" if sids is not None else "")
                 + (" AND Merchandising IN :operators" if operators is not None else "") + " ORDER BY Shop_Name")
    if sids is not None:
        query = query.bindparams(bindparam("sids", expanding=True))
    if operators is not None:
        query = query.bindparams(bindparam("operators", expanding=True))
    shops = [{"sid": str(r[0]), "name": r[1], "operator": r[2] or "",
              **({"department": r[3] or ""} if include_department else {}), **shop_warehouse_scope(r[3], r[4], r[2])}
             for r in conn.execute(query, {"sids": sids, "operators": operators})]
    names = sorted({shop["operator"] for shop in shops if shop["operator"]})
    return {"operators": names, "shops": shops}


def load_channel_options(conn, shops):
    """Existing shipment channels for shops the caller may access."""
    if not shops:
        return {}
    query = text("""SELECT DISTINCT delivery_store, transport_channel
                    FROM sku_details
                    WHERE delivery_store IN :shops
                      AND transport_channel IS NOT NULL AND transport_channel <> ''""").bindparams(bindparam("shops", expanding=True))
    channels = defaultdict(set)
    for store, channel in conn.execute(query, {"shops": sorted(set(shops))}):
        value = str(channel).strip()
        if value and len(value) <= 200:
            channels[store].add(value)
    return {shop: sorted(values) for shop, values in channels.items()}


def resolve_destination(options, operator, shop_sid, required=False):
    shops = [shop for shop in options["shops"] if not operator or shop["operator"] == operator]
    if not shop_sid and operator and len(shops) == 1:
        shop_sid = shops[0]["sid"]
    if shop_sid:
        shop = next((shop for shop in shops if shop["sid"] == shop_sid), None)
        if shop is None:
            raise HTTPException(403, "目标店铺不在当前运营或店铺权限范围内")
        return shop
    if required:
        raise HTTPException(422, "请先选择本次凑货的目标店铺")
    return None


def operator_warehouse(operator):
    
    return "13964" if str(operator or "").strip() == "演示人员036" else None




JINGPU_WAREHOUSE_ID = "8905"

PUHUO_WAREHOUSE_ID = "15287"


def shop_warehouse_scope(team, wid, operator=""):
    from restock_board.jingpu_queue import JP_GROUPS
    jingpu = str(team or "").strip() in JP_GROUPS
    return {"scope": "jingpu" if jingpu else "puhuo",
            "warehouse_id": JINGPU_WAREHOUSE_ID if jingpu else operator_warehouse(operator) or PUHUO_WAREHOUSE_ID}


def destination_warehouse(destination):
    if destination.get("scope") != "jingpu":
        return operator_warehouse(destination.get("operator")) or PUHUO_WAREHOUSE_ID
    return JINGPU_WAREHOUSE_ID


def ph_only_operator(operator):
    from mwkj2_api.index_bi_router import PH_SKU_ONLY_PURCHASERS
    return not operator_warehouse(operator) and str(operator or "").strip() in (PH_SKU_ONLY_PURCHASERS | {"演示人员020"})


def operator_sku_filter(operator, expression):
    return business_line_filter_sql(expression, "puhuo") if ph_only_operator(operator) else "1=1"


def load_candidates(conn, sids, operator="", operators=None, shop_sid="", signed_loader=None, *, live_listings=None):
    if sids == [] or operators == []:
        return []
    scope = " AND s.sid IN :sids" if sids is not None else ""
    operator_scope = "p.product_developer = :operator" if operator else (
        "p.product_developer IN :operators" if operators is not None else "COALESCE(p.product_developer, '') <> ''")
    if shop_sid:
        operator_scope = """(i.sid = :target_sid OR (COALESCE(i.sid, '0') = '0' AND EXISTS (
            SELECT 1 FROM listing target WHERE target.local_sku = p.sku
            AND target.sid = :target_sid AND target.is_delete = '0')))"""
    
    sql = text(f"""
        SELECT DISTINCT i.order_sn, i.item_id, p.sku, i.sid,
               COALESCE(NULLIF(pp.wid, 0), i.wid) AS wid,
               i.quantity_real, i.quantity_entry, i.quantity_return,
               p.product_name, p.product_developer, p.cg_product_gross_weight, p.global_tags,
               o.remark AS order_remark,
               pp.plan_sn, pp.plan_remark, pp.quantity_plan,
               o.synced_at, o.source_update_time, o.status_shipped_text,
               p.is_combo
        FROM erp_purchase_order_items i
        JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
        LEFT JOIN erp_purchase_plans pp ON pp.plan_sn = i.plan_sn
        JOIN productlist p ON p.sku = COALESCE(NULLIF(pp.sku, ''), i.sku)
        WHERE {operator_scope}
          AND i.is_deleted = 0 AND COALESCE(i.source_is_delete, 0) = 0
          AND o.status <> -1 AND COALESCE(o.sub_status, 0) <> 7
          AND (pp.status IS NULL OR pp.status <> -3)
          AND (o.remark LIKE :new OR pp.plan_remark LIKE :new OR i.remark LIKE :new)
        ORDER BY i.sid, p.sku, wid, i.order_sn, i.item_id LIMIT 5001
    """)
    if not shop_sid and not operator and operators is not None:
        sql = sql.bindparams(bindparam("operators", expanding=True))
    rows = conn.execute(sql, dict(sids=sids, operator=operator, operators=operators,
                                 target_sid=shop_sid, new="%新品%")).mappings().all()
    if len(rows) > 5000:
        raise HTTPException(422, "新品采购明细超过5000行，请缩小运营范围")
    skus = sorted({r["sku"] for r in rows})
    if not skus:
        return []
    product_images = load_product_images(conn, skus)
    product_grades = load_product_grades(conn, skus)
    stmt = text("""SELECT sku, wid, product_valid_num, cangku_name, seller_id, product_id, fnsku
                   FROM cangku WHERE sku IN :skus""").bindparams(bindparam("skus", expanding=True))
    stocks = defaultdict(list)
    for r in conn.execute(stmt, {"skus": skus}).mappings():
        stocks[(r["sku"], str(r["wid"]))].append(dict(r))
    links_query = text("""SELECT l.sid, l.local_sku, l.seller_sku, l.asin, l.fnsku,
                          s.Shop_Name AS shop, s.Merchandising AS owner, s.Marketing_Team, s.wid
                      FROM listing l JOIN amz_shop_list s ON s.sid = l.sid
                      WHERE l.local_sku IN :skus AND l.is_delete = '0'
                      """).bindparams(bindparam("skus", expanding=True))
    links = defaultdict(set)
    shops = {}
    owners = {}
    destinations = {}
    sku_sids = defaultdict(set)
    for r in conn.execute(links_query, dict(skus=skus, sids=sids)).mappings():
        links[(str(r["sid"]), r["local_sku"])].add(
            tuple(str(r[k] or "").strip() for k in ("seller_sku", "asin", "fnsku"))
        )
        shops[str(r["sid"])] = r["shop"]
        owners[str(r["sid"])] = r["owner"]
        destinations[str(r["sid"])] = dict(sid=str(r["sid"]), name=r["shop"], operator=r["owner"],
            **shop_warehouse_scope(r["Marketing_Team"], r["wid"], r["owner"]))
        sku_sids[r["local_sku"]].add(str(r["sid"]))
    explicit_sids = {str(r["sid"]) for r in rows if r["sid"] and str(r["sid"]) != "0"}
    if shop_sid:
        explicit_sids.add(shop_sid)
    if sids is not None:
        explicit_sids.intersection_update(sids)
    if explicit_sids:
        statement = text("SELECT sid, Shop_Name, Merchandising, Marketing_Team, wid FROM amz_shop_list WHERE sid IN :sids").bindparams(bindparam("sids", expanding=True))
        for r in conn.execute(statement, {"sids": sorted(explicit_sids)}).mappings():
            shops[str(r["sid"])] = r["Shop_Name"]
            owners[str(r["sid"])] = r["Merchandising"]
            destinations[str(r["sid"])] = dict(sid=str(r["sid"]), name=r["Shop_Name"], operator=r["Merchandising"],
                **shop_warehouse_scope(r["Marketing_Team"], r["wid"], r["Merchandising"]))
    grouped = defaultdict(list)
    for raw in rows:
        purchase = dict(raw)
        sid = str(purchase["sid"] or "")
        if sid in ("", "0"):
            targets = sku_sids[purchase["sku"]]
            sid = shop_sid or (next(iter(targets)) if len(targets) == 1 else "")
        if sid and sids is not None and sid not in sids:
            continue
        if shop_sid and sid != shop_sid:
            continue
        required_wid = destination_warehouse(destinations.get(sid, {"operator": owners.get(sid)}))
        if ph_only_operator(owners.get(sid)) and not is_puhuo_sku(purchase["sku"]):
            continue
        if required_wid and str(purchase["wid"] or "") != required_wid:
            continue
        purchase["shop"] = shops.get(sid, "")
        grouped[(sid, purchase["sku"], str(purchase["wid"] or ""))].append(purchase)
    
    
    all_query = text("""SELECT DISTINCT i.order_sn, i.item_id,
                              COALESCE(NULLIF(pp.sku, ''), i.sku) AS sku, i.sid,
                              COALESCE(NULLIF(pp.wid, 0), i.wid) AS wid,
                              i.quantity_real, i.quantity_entry, i.quantity_return,
                              pp.plan_sn, o.synced_at
                       FROM erp_purchase_order_items i
                       JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
                       LEFT JOIN erp_purchase_plans pp ON pp.plan_sn = i.plan_sn
                       WHERE COALESCE(NULLIF(pp.sku, ''), i.sku) IN :skus
                         AND i.is_deleted = 0 AND COALESCE(i.source_is_delete, 0) = 0
                         AND o.status <> -1 AND COALESCE(o.sub_status, 0) <> 7
                         AND (pp.status IS NULL OR pp.status <> -3)
                       LIMIT 10001""").bindparams(bindparam("skus", expanding=True))
    all_rows = conn.execute(all_query, {"skus": skus}).mappings().all()
    if len(all_rows) > 10000:
        raise HTTPException(422, "采购追溯记录超过10000行，请缩小运营或店铺范围")
    current_purchases = defaultdict(list)
    for raw in all_rows:
        purchase = dict(raw)
        sid = str(purchase["sid"] or "")
        if sid in ("", "0"):
            targets = sku_sids[purchase["sku"]]
            sid = shop_sid or (next(iter(targets)) if len(targets) == 1 else "")
        key = (sid, purchase["sku"], str(purchase["wid"] or ""))
        if key in grouped:
            current_purchases[key].append(purchase)
    pending_orders = sorted({r["order_sn"] for purchases in current_purchases.values() for r in purchases
                             if quantity(r["quantity_entry"]) == 0
                             and (quantity(r["quantity_real"]) or 0) > (quantity(r["quantity_return"]) or 0)})
    signed_orders = signed_loader(pending_orders) if signed_loader and pending_orders else {}
    plans_query = text(f"""SELECT sd.delivery_store, sd.sku_code, sd.serial_number, sd.plan_quantity,
                            sd.actual_quantity, sd.delivery_date, sp.start_time, sp.end_time, sp.status, sp.current_node,
                            {_WAREHOUSE_TASKS_SQL}
                      FROM sku_details sd
                      LEFT JOIN shipping_process sp ON sp.serial_number = sd.serial_number
                      JOIN amz_shop_list s ON s.Shop_Name = sd.delivery_store
                      WHERE sd.sku_code IN :skus {scope}""").bindparams(bindparam("skus", expanding=True))
    if sids is not None:
        plans_query = plans_query.bindparams(bindparam("sids", expanding=True))
    plans = defaultdict(list)
    for r in conn.execute(plans_query, dict(skus=skus, sids=sids)).mappings():
        plans[(r["delivery_store"], r["sku_code"])].append(dict(r))
    shared_purchases = defaultdict(list)
    for (sid, sku, wid), purchases in current_purchases.items():
        shared_purchases[(sid, sku)].extend(purchases)
    result = []
    for (sid, sku, wid), new_purchases in grouped.items():
        first = new_purchases[0]
        purchases = current_purchases.get((sid, sku, wid), new_purchases)
        check_purchase = purchase_check(purchases, signed_orders)
        local_entered = [quantity(r["quantity_entry"]) for r in purchases]
        local_entered_quantity = entered_purchase_units(purchases)
        entered_refs = sorted({r["order_sn"] for r in purchases if (quantity(r["quantity_entry"]) or 0) > 0})
        local_signed = 0 if quantity(first.get("is_combo")) == 1 else signed_unentered(purchases, signed_orders)
        signed_refs = sorted({r["order_sn"] for r in purchases if r["order_sn"] in signed_orders
                              and quantity(r["quantity_entry"]) == 0
                              and (quantity(r["quantity_real"]) or 0) > (quantity(r["quantity_return"]) or 0)})
        purchases = shared_purchases[(sid, sku)]
        
        ids = [(r["order_sn"], r["item_id"]) for r in purchases]
        values = [quantity(r["quantity_real"]) for r in purchases]
        entered = [quantity(r["quantity_entry"]) for r in purchases]
        matched = links.get((sid, sku), set())
        issue_detail = ""
        if live_listings and sid == shop_sid:
            matched, issue_detail, _ = resolve_listing_links(matched, live_listings.get(sku.casefold()))
        offered = next(iter(matched)) if len(matched) == 1 else ("", "", "")
        stock_rows = stocks.get((sku, wid), [])
        stock_parts = warehouse_stock(stock_rows, sid, offered[2])
        stock = stock_parts["available"]
        prior = plans.get((first["shop"], sku), [])
        active = [r for r in prior if recent_plan(r)]
        reserved_values = [pending_reservation(r) for r in active]
        ambiguous = (len(set(ids)) != len(ids) or None in values or None in entered
                     or None in reserved_values)
        is_combo = quantity(first.get("is_combo")) == 1
        if is_combo:
            plan_quantities = {r["plan_sn"]: quantity(r["quantity_plan"]) for r in new_purchases}
            demand = sum(plan_quantities.values()) if None not in plan_quantities and None not in plan_quantities.values() else None
            ambiguous = ambiguous or demand is None
        else:
            returned = [quantity(r["quantity_return"]) for r in purchases]
            ambiguous = ambiguous or None in returned
            demand = max(0, sum(values) - sum(returned)) if None not in values and None not in returned else None
        reserved = sum(reserved_values) if None not in reserved_values else None
        group_wids = {str(purchase["wid"] or "") for purchase in purchases}
        group_stocks = [stocks.get((sku, group_wid), []) for group_wid in group_wids]
        group_available = [warehouse_stock(entries, sid, offered[2])["available"] for entries in group_stocks]
        group_signed = 0 if is_combo else signed_unentered(purchases, signed_orders)
        remaining = max(0, sum(group_available) + group_signed - reserved) if (
            None not in group_available and reserved is not None) else None
        if is_combo and remaining is not None:
            remaining = min(remaining, demand)
        reason = ""
        if ambiguous or not wid or stock is None:
            reason = "采购/仓库/已有计划信息待核对"
        elif not sid:
            reason = "目标店铺待核对" if len(sku_sids[sku]) > 1 else "待补链接"
        elif not is_combo and sum(local_entered) == 0 and local_signed == 0:
            reason = "待入库（采购尚无入库记录）"
        elif len(matched) > 1 or issue_detail == LIVE_LINK_CONFLICT:
            reason = "链接匹配冲突"
        elif not matched or not all(next(iter(matched))):
            reason = "待补链接"
        elif stock == 0 and local_signed == 0:
            reason = "待组装或待入库" if is_combo else "待入库"
        elif not remaining:
            reason = "近期待处理计划已占用可发量" if reserved else "无仓库可用库存"
        offered = next(iter(matched)) if len(matched) == 1 else ("", "", "")
        status_label, grade, grade_source = product_status(sid, sku, product_grades, first["global_tags"])
        row = dict(sid=sid, sku=sku, wid=wid, shop=first["shop"], operator=first["product_developer"],
                   developer=first["product_developer"],
                   product_status=status_label, product_grade=grade, product_status_source=grade_source,
                   first_shipment_status=first_shipment_status(
                       prior if sid and str(first["shop"] or "").strip() else None) if status_label == "新品" else "",
                   product_name=first["product_name"], product_group=first["product_name"],
                   image_url=product_images.get(sku, ""),
                   unit_weight_g=unit_weight_grams(first["cg_product_gross_weight"]),
                   warehouse=stock_parts.get("warehouse") or wid,
                   demand=demand, planned=reserved, pending_reserved=reserved,
                   remaining=remaining, available=stock,
                   public_available=stock_parts["public_available"], owned_available=stock_parts["owned_available"],
                   public_unlabeled_available=stock_parts["public_unlabeled_available"],
                   public_labeled_available=stock_parts["public_labeled_available"],
                   entered_quantity=local_entered_quantity, entered_orders=entered_refs,
                   signed_available=local_signed, signed_orders=signed_refs,
                   signed_evidence=[signed_orders[sn] for sn in signed_refs],
                   signed_resources=[] if is_combo else signed_resources(
                       [purchase for purchase in purchases if str(purchase["wid"] or "") == wid], signed_orders),
                   signed_public_available=0 if is_combo else signed_unentered(
                       [r for r in purchases if str(r["wid"] or "") == wid and str(r["sid"] or "0") == "0"],
                       signed_orders),
                   quantity=min(remaining, stock + local_signed) if not reason else 0,
                   max_quantity=min(remaining, stock + local_signed) if not reason else 0,
                   msku=offered[0], asin=offered[1], fnsku=offered[2],
                   status=reason or "可发货", is_combo=is_combo,
                   shipping_plans=plan_evidence(prior),
                   purchase_orders=sorted(set(r["order_sn"] for r in purchases)),
                   purchase_plans=sorted(set(r["plan_sn"] for r in purchases if r["plan_sn"])),
                   source_synced_at=max((str(r["synced_at"] or "") for r in purchases), default=""))
        if issue_detail:
            row["issue_detail"] = issue_detail
        row.update(check_purchase)
        row["key"] = row_key(row)
        result.append(row)
    
    
    return suggest_variant_groups(attach_assembly_supply(conn, protect_shared_reservations(conn, result), signed_loader,
                                                       destinations=destinations))


LIVE_LINK_CONFLICT = "领星回查发现链接冲突，请核对目标店铺的商品配对"


def read_listing_links(conn, sid, skus):
    links = defaultdict(set)
    if not skus:
        return links
    query = text("""SELECT local_sku, seller_sku, asin, fnsku FROM listing
                    WHERE sid = :sid AND local_sku IN :skus AND is_delete = '0'""").bindparams(bindparam("skus", expanding=True))
    for row in conn.execute(query, {"sid": sid, "skus": skus}).mappings():
        codes = (str(row[key] or "") for key in ("seller_sku", "asin", "fnsku"))
        links[row["local_sku"].casefold()].add(tuple(code if code.strip() else "" for code in codes))
    return links


def matching_listing_links(links, offer):
    if offer is None:
        return links
    expected = (offer["seller_sku"].strip().casefold(), offer["asin"].strip().casefold())
    return {link for link in links if (link[0].strip().casefold(), link[1].strip().casefold()) == expected}


def pending_listing_skus(conn, destination, skus, offers=None):
    if ph_only_operator(destination.get("operator")):
        skus = [sku for sku in skus if is_puhuo_sku(sku)]
    links = read_listing_links(conn, destination["sid"], skus)
    targets = {sku.casefold(): value for sku, value in (offers or {}).items()}
    pending = []
    for sku in skus:
        matched = matching_listing_links(links[sku.casefold()], targets.get(sku.casefold()))
        if not matched or (len(matched) == 1 and not all(next(iter(matched)))):
            pending.append(sku)
    return pending


def resolve_listing_links(local, result, offer=None):
    matched = matching_listing_links(local, offer)
    if not result or len(matched) > 1 or (matched and all(next(iter(matched)))):
        return matched, "", "listing"
    status = result["status"]
    if status == "not_checked":
        return matched, "本次未回查此商品，请缩小范围后重试", "listing"
    if status == "unavailable":
        return matched, "领星 Listing 暂时无法核验，请稍后重试", "listing"
    online = {
        (row["msku"], row["asin"], row["fnsku"]) for row in result["candidates"]
    }
    if offer:
        expected = (offer["seller_sku"].strip(), offer["asin"].strip())
        online = {link for link in online if link[:2] == expected}
    if len(online) > 1:
        return set(), LIVE_LINK_CONFLICT, "listing"
    if not online:
        return matched, "领星未查到目标店铺的匹配链接", "listing"
    live = next(iter(online))
    known = matched or {row for row in local if offer and row[0].strip().casefold() == live[0].casefold()}
    if any(any(old and new and old.strip() != new
               for old, new in zip(row, live)) for row in known):
        return set(), LIVE_LINK_CONFLICT, "listing"
    if not all(live):
        return matched, "领星链接的编码仍未齐全", "listing"
    if matched:
        live = tuple(old or new for old, new in zip(next(iter(matched)), live))
    return {live}, "", "live"


def load_manual_candidates(conn, destination, skus, signed_loader=None, include_entered=False, offers=None,
                           apply_shared_reservations=True, live_listings=None):
    """An explicit destination may use available finished stock from any developer."""
    required_wid = destination_warehouse(destination)
    if ph_only_operator(destination.get("operator")):
        skus = [sku for sku in skus if is_puhuo_sku(sku)]
    if not skus:
        return []
    query = text("SELECT DISTINCT sku, product_name, product_developer, is_combo, cg_product_gross_weight, global_tags FROM productlist WHERE sku IN :skus").bindparams(bindparam("skus", expanding=True))
    products = defaultdict(list)
    for row in conn.execute(query, {"skus": skus}).mappings():
        products[row["sku"].casefold()].append(dict(row))
    
    skus = list(dict.fromkeys(products[sku.casefold()][0]["sku"] if products[sku.casefold()] else sku
                             for sku in skus))
    products = {sku: products[sku.casefold()] for sku in skus}
    canonical = {sku.casefold(): sku for sku in skus}
    def sku_key(value):
        return canonical.get(str(value or "").casefold(), value)
    if offers is not None:
        if len({sku_key(key) for key in offers}) != len(offers):
            raise HTTPException(409, "同一SKU对应多个发货目标，请重新核对商品链接")
        offers = {sku_key(key): value for key, value in offers.items()}
    product_images = load_product_images(conn, skus)
    product_grades = defaultdict(set)
    for (sid, sku), grades in load_product_grades(conn, skus).items():
        product_grades[(sid, sku_key(sku))].update(grades)
    query = text("SELECT sku, wid, product_valid_num, cangku_name, seller_id, product_id, fnsku FROM cangku WHERE sku IN :skus").bindparams(bindparam("skus", expanding=True))
    stocks = defaultdict(lambda: defaultdict(list))
    stock_rows = [row for row in conn.execute(query, {"skus": skus}).mappings()
                  if not required_wid or str(row["wid"] or "") == required_wid]
    exact_stock = {row["sku"] for row in stock_rows if row["sku"] in products}
    for row in stock_rows:
        
        if row["sku"] != sku_key(row["sku"]) and sku_key(row["sku"]) in exact_stock: continue
        stocks[sku_key(row["sku"])][str(row["wid"] or "")].append(dict(row))
    
    links = read_listing_links(conn, destination["sid"], skus)
    live_by_sku = {sku.casefold(): value for sku, value in (live_listings or {}).items()}
    query = text("""SELECT DISTINCT COALESCE(NULLIF(pp.sku, ''), i.sku) AS sku,
                           i.order_sn, i.item_id, i.sid, i.wid, i.ware_house_name,
                           i.quantity_real, i.quantity_entry, i.quantity_return, i.quantity_receive AS stock_pending_quantity, o.status_text AS stock_order_status,
                           pp.plan_sn, o.synced_at,
                           o.source_update_time, o.status_shipped_text,
                           o.remark AS order_remark, pp.plan_remark, i.remark AS item_remark
                    FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
                    LEFT JOIN erp_purchase_plans pp ON pp.plan_sn = i.plan_sn
                    WHERE COALESCE(NULLIF(pp.sku, ''), i.sku) IN :skus
                      AND i.is_deleted = 0 AND COALESCE(i.source_is_delete, 0) = 0
                      AND o.status <> -1 AND COALESCE(o.sub_status, 0) <> 7
                      AND (pp.status IS NULL OR pp.status <> -3) LIMIT 10001""").bindparams(bindparam("skus", expanding=True))
    purchases = conn.execute(query, {"skus": skus}).mappings().all()
    if required_wid:
        purchases = [row for row in purchases if str(row["wid"] or "") == required_wid]
    if len(purchases) > 10000:
        raise HTTPException(422, "采购追溯记录超过10000行，请分批输入SKU")
    pending_orders = sorted({r["order_sn"] for r in purchases
                             if str(r["sid"] or "0") in {"0", destination["sid"]}
                             and signed_pending_quantity(r) > 0})
    signed_orders = signed_loader(pending_orders) if signed_loader and pending_orders else {}
    traces = defaultdict(list)
    for row in purchases:
        traces[sku_key(row["sku"])].append({**row, "sku": sku_key(row["sku"])})
    query = text(f"""SELECT sd.sku_code, sd.serial_number, sd.plan_quantity, sd.actual_quantity,
                           sd.delivery_date, sp.start_time, sp.end_time, sp.status, sp.current_node,
                           {_WAREHOUSE_TASKS_SQL}
                    FROM sku_details sd LEFT JOIN shipping_process sp ON sp.serial_number = sd.serial_number
                    WHERE sd.delivery_store = :shop AND sd.sku_code IN :skus""").bindparams(bindparam("skus", expanding=True))
    plans = defaultdict(list)
    for row in conn.execute(query, {"shop": destination["name"], "skus": skus}).mappings():
        plans[sku_key(row["sku_code"])].append(dict(row))
    result = []
    for sku in skus:
        registered = products[sku]
        product = registered[0] if registered else {}
        purchase_rows = traces[sku]
        signed_rows = [r for r in purchase_rows if str(r["sid"] or "0") in {"0", destination["sid"]}]
        check_by_wid = defaultdict(list)
        for purchase in signed_rows:
            check_by_wid[str(purchase["wid"] or "")].append(purchase)
        check_purchase = {wid: purchase_check(rows, signed_orders) for wid, rows in check_by_wid.items()}
        signed_by_wid = defaultdict(list)
        if quantity(product.get("is_combo")) != 1:
            for purchase in signed_rows:
                signed_by_wid[str(purchase["wid"] or "")].append(purchase)
        offer = offers[sku] if offers is not None else None
        matched, listing_issue, fnsku_source = resolve_listing_links(
            links[sku.casefold()], live_by_sku.get(sku.casefold()), offer
        )
        offered = next(iter(matched)) if len(matched) == 1 else ("", "", "")
        manual_fnsku = (offers[sku].get("manual_fnsku") or "").strip() if offers is not None else ""
        manual_fnsku_allowed = len(matched) == 1 and bool(offered[0] and offered[1]) and not offered[2]
        if manual_fnsku:
            if len(matched) != 1 or not all(offered[:2]):
                raise HTTPException(409, "手填FNSKU须对应唯一的店铺、MSKU和ASIN，请重新核对链接")
            if offered[2] and offered[2] != manual_fnsku:
                raise HTTPException(409, "领星已有不同FNSKU，请刷新后核对，不能用手填值覆盖")
            if manual_fnsku_allowed:
                offered = (*offered[:2], manual_fnsku)
        warehouses = set(stocks[sku]) | {wid for wid, purchases_for_wid in signed_by_wid.items()
                                         if wid and signed_unentered(purchases_for_wid, signed_orders)}
        warehouses.update(wid for wid, evidence in check_purchase.items()
                          if evidence["purchase_unentered_quantity"] != 0)
        if include_entered:
            warehouses.update(wid for wid, purchase_rows in signed_by_wid.items()
                              if wid and entered_purchase_units(purchase_rows))
        stock_parts = {wid: warehouse_stock(stocks[sku][wid], destination["sid"], offered[2]) for wid in warehouses}
        invalid_stock = any(parts["available"] is None for parts in stock_parts.values())
        total_available = (sum(parts["available"] for parts in stock_parts.values())
                           + sum(signed_unentered(signed_by_wid[wid], signed_orders) for wid in warehouses)) if not invalid_stock else None
        reservations = [pending_reservation(plan) for plan in plans[sku] if recent_plan(plan)]
        pending_reserved = sum(reservations) if None not in reservations else None
        remaining = max(0, total_available - pending_reserved) if pending_reserved is not None and total_available is not None else None
        for wid in sorted(warehouses or {required_wid or ""}):
            status_label, grade, grade_source = product_status(destination["sid"], sku, product_grades,
                                                                 product.get("global_tags"))
            if len(registered) != 1:
                status_label, grade, grade_source = "待核对", "", "SKU未登记" if not registered else "产品登记冲突"
            entries = stocks[sku][wid]
            parts = stock_parts.get(wid, dict(available=0, public_available=0, owned_available=0,
                                             public_unlabeled_available=0, public_labeled_available=0))
            available = parts["available"]
            local_signed = signed_unentered(signed_by_wid[wid], signed_orders)
            local_entered = entered_purchase_units(signed_by_wid[wid])
            signed_refs = sorted({r["order_sn"] for r in signed_by_wid[wid]
                                  if r["order_sn"] in signed_orders
                                  and signed_pending_quantity(r) > 0})
            entered_refs = sorted({r["order_sn"] for r in signed_by_wid[wid]
                                   if (quantity(r["quantity_entry"]) or 0) > 0})
            reason = ""
            issue_detail = ""
            if not registered:
                reason = "SKU未登记"
            elif len(registered) > 1:
                reason = "产品登记冲突"
            elif not wid or available is None:
                reason = "仓库库存待核对" if entries else "无仓库可用库存"
            elif invalid_stock:
                reason = "仓库库存待核对"
            elif len(matched) > 1 or listing_issue == LIVE_LINK_CONFLICT:
                reason = "目标店铺链接匹配冲突"
                issue_detail = listing_issue
            elif not matched or not all(offered):
                reason = "目标店铺待补链接"
                issue_detail = listing_issue or ("未找到目标店铺链接" if not matched else "缺少" + "/".join(
                    field for field, value in zip(("MSKU", "ASIN", "FNSKU"), offered) if not value))
            elif remaining is None:
                reason = "已有发货计划数量待核对"
            elif remaining == 0 and pending_reserved:
                reason = "待处理计划已占用可发量"
            elif available == 0 and local_signed == 0:
                reason = "无仓库可用库存"
            row = dict(sid=destination["sid"], shop=destination["name"], operator=destination["operator"],
                       sku=sku, wid=wid, developer=product.get("product_developer", ""),
                       product_status=status_label, product_grade=grade, product_status_source=grade_source,
                       first_shipment_status=first_shipment_status(
                           plans[sku] if destination["sid"] and str(destination["name"] or "").strip()
                           else None) if status_label == "新品" else "",
                       unit_weight_g=unit_weight_grams(product.get("cg_product_gross_weight")),
                       product_name=product.get("product_name") or sku, product_group=product.get("product_name") or sku,
                       image_url=product_images.get(sku, ""),
                       warehouse=parts.get("warehouse") or
                                 next((r["ware_house_name"] for r in signed_by_wid[wid] if r["ware_house_name"]), wid or "待核对"),
                       available=available, entered_quantity=local_entered,
                       public_available=parts["public_available"], owned_available=parts["owned_available"],
                       public_unlabeled_available=parts["public_unlabeled_available"],
                       public_labeled_available=parts["public_labeled_available"],
                       entered_orders=entered_refs, signed_available=local_signed,
                       signed_orders=signed_refs, signed_evidence=[signed_orders[sn] for sn in signed_refs],
                       signed_resources=signed_resources(signed_by_wid[wid], signed_orders),
                       signed_public_available=signed_unentered(
                           [r for r in signed_by_wid[wid] if str(r["sid"] or "0") == "0"], signed_orders),
                       pending_reserved=pending_reserved, remaining=remaining,
                       quantity=min(available + local_signed, remaining) if not reason else 0,
                       max_quantity=min(available + local_signed, remaining) if not reason else 0,
                       msku=offered[0], asin=offered[1], fnsku=offered[2], manual=True,
                       manual_fnsku_allowed=manual_fnsku_allowed,
                       fnsku_source="manual" if manual_fnsku_allowed and manual_fnsku else fnsku_source,
                       status=reason or "可发货", issue_detail=issue_detail, is_combo=quantity(product.get("is_combo")) == 1,
                       shipping_plans=plan_evidence(plans[sku]),
                       purchase_orders=sorted({r["order_sn"] for r in signed_rows}),
                       purchase_plans=sorted({r["plan_sn"] for r in signed_rows if r["plan_sn"]}),
                       source_synced_at=max((str(r["synced_at"] or "") for r in signed_rows), default=""))
            if listing_issue and not (manual_fnsku_allowed and manual_fnsku):
                row["listing_issue"] = listing_issue
                if offer is not None:
                    row.update(requested_msku=offer["seller_sku"], requested_asin=offer["asin"])
            row.update(check_purchase.get(wid, purchase_check([], signed_orders)))
            row["key"] = row_key(row)
            result.append(row)
    protected = protect_shared_reservations(conn, result) if apply_shared_reservations else result
    return suggest_variant_groups(attach_assembly_supply(conn, protected, signed_loader,
                                                       destinations={destination["sid"]: destination}))


def protect_shared_reservations(conn, rows):
    """Legacy plans lack source/warehouse: constrain shared supply, never another shop's private stock."""
    if not rows:
        return rows
    normalize = lambda value: str(value or "").strip().casefold()
    skus = sorted({row["sku"] for row in rows})
    query = text(f"""SELECT sd.sku_code, sd.delivery_store, sd.plan_quantity, sd.actual_quantity, sd.fnsku AS planned_fnsku,
                           sd.delivery_date, sp.start_time, sp.status, sp.current_node, {_WAREHOUSE_TASKS_SQL}
                    FROM sku_details sd LEFT JOIN shipping_process sp ON sp.serial_number=sd.serial_number
                    WHERE sd.sku_code IN :skus
                      AND (sp.status IS NULL OR UPPER(sp.status) NOT IN ('APPROVED','CANCELED','REJECTED'))
                    LIMIT 10001""").bindparams(bindparam("skus", expanding=True))
    plans = conn.execute(query, {"skus": skus}).mappings().all()
    if len(plans) > 10000:
        raise HTTPException(422, "未执行发货计划过多，请缩小产品范围")
    if not plans:
        return rows
    grouped = defaultdict(list)
    for row in rows:
        grouped[(row["sid"], normalize(row["shop"]), normalize(row["sku"]))].append(row)
    for (sid, shop, sku), candidates in grouped.items():
        reservations, peer_plans = [], defaultdict(list)
        for plan in plans:
            if normalize(plan["sku_code"]) != sku or normalize(plan["delivery_store"]) == shop:
                continue  
            label = str(plan["planned_fnsku"] or "").strip()
            if normalize(label) in {"unknown", "null", "none", "未提供", "待核对", "-"}:
                label = ""
            peer_plans[(normalize(plan["delivery_store"]), label)].append(plan)
        for (_, peer_label), forms in peer_plans.items():
            forms = [plan for plan in forms if pending_reservation(plan) != 0]
            if not forms:
                continue
            counts = [pending_reservation(plan) for plan in forms]
            if None in counts or any(str(plan["status"] or "").upper() != "PENDING" or not recent_plan(plan) for plan in forms):
                reservations.append((peer_label, None))
                continue
            
            
            count = sum(counts)
            if count:
                reservations.append((peer_label, count))
        if not reservations:
            continue
        capacities = []
        unknown_rows = set()
        for row in candidates:
            available, signed = row["available"], row.get("signed_available", 0)
            if available is None:
                capacities.append(None)
                continue
            owned = row.get("owned_available") or 0
            own_stock = owned if owned > 0 else 0
            shared_stock = max(0, available - own_stock)
            public_signed = row.get("signed_public_available", 0)
            private = own_stock + max(0, signed - public_signed)
            shared = shared_stock + public_signed
            labeled = row.get("public_labeled_available") or 0
            generic = shared - labeled
            generic_reserved, general_reserved = 0, 0
            generic_unknown, general_unknown = False, False
            for peer_label, count in reservations:
                different_label = peer_label and row["fnsku"] and normalize(peer_label) != normalize(row["fnsku"])
                if different_label and generic == 0:
                    continue
                if count is None:
                    if different_label:
                        generic_unknown = True
                    else:
                        general_unknown = True
                elif different_label:
                    generic_reserved += count
                else:
                    general_reserved += count
            uncertain = generic_unknown or general_unknown
            reserved = generic_reserved + general_reserved
            generic_cap = 0 if generic_unknown else max(0, generic - generic_reserved)
            shared_cap = 0 if general_unknown else max(0, generic_cap + labeled - general_reserved)
            capacity = private + shared_cap
            if uncertain and shared > 0 and private == 0 and capacity == 0:
                unknown_rows.add(row["key"])
            row.update(cross_shop_pending_reserved=None if uncertain else reserved,
                       cross_shop_issue=("其他店未执行计划的数量或状态待核，公共通用/归属不明部分待核；已明确专属或本店贴标来源单独核验"
                                         if uncertain else
                                         "未执行计划缺少仓库/货源信息，不能确认已使用其他店专属库存；各仓公共来源按全部未执行量保守保护，不是已确认的实物分摊"),
                       allocation_available=own_stock + min(shared_stock, shared_cap),
                       allocation_signed_available=max(0, signed - public_signed) + max(0, shared_cap - shared_stock))
            capacities.append(capacity)
        target_reserved = candidates[0].get("pending_reserved")
        total = None if None in capacities or target_reserved is None else max(0, sum(capacities) - target_reserved)
        for row, capacity in zip(candidates, capacities):
            if row.get("remaining") is None or total is None:
                row["remaining"] = None
            else:
                row["remaining"] = min(row["remaining"], total)
            if row["key"] in unknown_rows:
                row["remaining"] = None
            if row["status"] == "可发货":
                if row["remaining"] is None:
                    row["status"] = "跨店公共库存占用待核对"
                elif not row["remaining"] or not capacity:
                    row["status"] = "跨店未执行计划已占用公共可发量"
            row["quantity"] = row["max_quantity"] = min(capacity, row["remaining"]) if row["status"] == "可发货" else 0
    return rows


def pending_purchase_rows(conn, destination, include_entered=False, skus=None, include_operator_public=False):
    """Pending purchases; optionally include already-entered items for the arrival list."""
    unentered = "(i.quantity_entry = 0 AND i.quantity_real > i.quantity_return)"
    condition = f"({unentered} OR i.quantity_entry > 0)" if include_entered else unentered
    sku_filter = "AND COALESCE(NULLIF(pp.sku, ''), i.sku) IN :skus" if skus else ""
    required_wid = destination_warehouse(destination)
    warehouse_filter = "AND i.wid=:required_wid" if required_wid else ""
    business_filter = operator_sku_filter(destination.get("operator"), "COALESCE(NULLIF(pp.sku,''),i.sku)")
    operator_public = """OR EXISTS (SELECT 1 FROM productlist p
                          WHERE p.sku = COALESCE(NULLIF(pp.sku, ''), i.sku)
                            AND p.product_developer = :operator)""" if include_operator_public else ""
    query = text(f"""SELECT DISTINCT COALESCE(NULLIF(pp.sku, ''), i.sku) AS sku,
                           i.order_sn, i.item_id, i.wid, i.ware_house_name, i.quantity_real, i.quantity_entry, i.quantity_return
                    FROM erp_purchase_order_items i
                    JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
                    LEFT JOIN erp_purchase_plans pp ON pp.plan_sn = i.plan_sn
                    WHERE (i.sid = :sid OR (i.sid = '0' AND (EXISTS (
                        SELECT 1 FROM listing target
                        WHERE target.sid = :sid AND target.is_delete = '0'
                          AND target.local_sku = COALESCE(NULLIF(pp.sku, ''), i.sku))
                        {operator_public})))
                      AND {condition}
                      {sku_filter}
                      {warehouse_filter}
                      AND {business_filter}
                      AND i.is_deleted = 0 AND COALESCE(i.source_is_delete, 0) = 0
                      AND o.status <> -1 AND COALESCE(o.sub_status, 0) <> 7
                      AND (pp.status IS NULL OR pp.status <> -3)
                    LIMIT 5001""")
    params = {"sid": destination["sid"], "required_wid": required_wid}
    if include_operator_public:
        params["operator"] = destination["operator"]
    if skus:
        query = query.bindparams(bindparam("skus", expanding=True))
        params["skus"] = skus
    purchases = conn.execute(query, params).mappings().all()
    if len(purchases) > 5000:
        raise HTTPException(422, "该店铺待入库采购明细超过5000行，请缩小范围")
    pending = [row for row in purchases
               if (quantity(row["quantity_real"]) is not None
                   and quantity(row["quantity_entry"]) is not None
                   and quantity(row["quantity_return"]) is not None
                   and ((quantity(row["quantity_entry"]) == 0
                         and quantity(row["quantity_real"]) > quantity(row["quantity_return"]))
                        or (include_entered and quantity(row["quantity_entry"]) > 0)))]
    from .assembly_supply import find_assembly_skus, load_assembly_supply
    parents = list(skus) if skus else find_assembly_skus(
        conn, destination, required_wid=required_wid or None)["skus"]
    parents = [sku for sku in parents if not ph_only_operator(destination["operator"]) or is_puhuo_sku(sku)]
    if parents:
        query = text("SELECT DISTINCT sku FROM productlist WHERE sku IN :skus AND is_combo=1").bindparams(bindparam("skus", expanding=True))
        parents = [row["sku"] for row in conn.execute(query, {"skus": parents}).mappings()]
    if parents:
        supply = load_assembly_supply(conn, destination, parents, None, required_wid=required_wid or None)
        indexed = {(row["sku"], row["order_sn"], str(row["item_id"]), str(row["wid"])): row for row in pending}
        for row in supply.get("pending_rows", []):
            indexed[(row["sku"], row["order_sn"], str(row["item_id"]), str(row["wid"]))] = row
        pending = list(indexed.values())
        if len(pending) > 5000:
            raise HTTPException(422, "该店铺待入库子件明细超过5000行，请缩小范围")
    return pending


def load_pending_signature_page(conn, destination, signed_loader, offset=0, limit=20):
    """A bounded SKU cursor; unverified procurement is a check item, never draft capacity."""
    scope = """(i.sid=:sid OR (COALESCE(i.sid,'0') IN ('','0') AND (
        EXISTS (SELECT 1 FROM listing l WHERE l.sid=:sid AND l.is_delete='0'
                AND l.local_sku=COALESCE(NULLIF(pp.sku,''),i.sku))
        OR EXISTS (SELECT 1 FROM productlist p WHERE p.sku=COALESCE(NULLIF(pp.sku,''),i.sku)
                   AND p.product_developer=:operator))))"""
    valid = f"""FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
        LEFT JOIN erp_purchase_plans pp ON pp.plan_sn=i.plan_sn
        WHERE {scope} AND i.quantity_entry=0
          AND (i.quantity_real>i.quantity_return OR i.quantity_real IS NULL OR i.quantity_return IS NULL)
          AND i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0
          AND o.status<>-1 AND COALESCE(o.sub_status,0)<>7 AND (pp.status IS NULL OR pp.status<>-3)"""
    cursor, items, has_more = offset, [], False
    params = {"sid": destination["sid"], "operator": destination["operator"]}
    valid += " AND " + operator_sku_filter(destination["operator"], "COALESCE(NULLIF(pp.sku,''),i.sku)")
    required_wid = destination_warehouse(destination)
    if required_wid:
        valid += " AND i.wid=:required_wid"
        params["required_wid"] = required_wid
    
    
    for _ in range(4):
        size = min(50, max(1, limit - len(items)))
        sku_query = text("SELECT DISTINCT COALESCE(NULLIF(pp.sku,''),i.sku) AS sku " + valid
                         + " ORDER BY sku LIMIT :size OFFSET :offset")
        skus = [raw["sku"] for raw in conn.execute(sku_query, {**params, "size": size + 1, "offset": cursor}).mappings()]
        has_more = len(skus) > size
        page_skus = skus[:size]
        if not page_skus:
            has_more = False
            break
        query = text("""SELECT DISTINCT COALESCE(NULLIF(pp.sku,''),i.sku) AS sku,
                    i.order_sn,i.item_id,i.wid,i.ware_house_name,i.quantity_real,i.quantity_return,o.synced_at """
                     + valid + " AND COALESCE(NULLIF(pp.sku,''),i.sku) IN :skus LIMIT 10001").bindparams(
                         bindparam("skus", expanding=True))
        purchases = conn.execute(query, {**params, "skus": page_skus}).mappings().all()
        if len(purchases) > 10000:
            raise HTTPException(422, "本页采购明细超过10000行，请按SKU核查")
        
        
        linked = pending_purchase_rows(conn, destination, skus=page_skus, include_operator_public=True)
        indexed = {(raw["sku"], raw["order_sn"], str(raw["item_id"]), str(raw["wid"])): dict(raw) for raw in purchases}
        for raw in linked:
            key = (raw["sku"], raw["order_sn"], str(raw["item_id"]), str(raw["wid"]))
            indexed.setdefault(key, dict(raw, synced_at=""))
        purchases = list(indexed.values())
        signed = signed_loader(sorted({raw["order_sn"] for raw in purchases}))
        product_query = text("SELECT DISTINCT sku,product_name,product_developer,global_tags FROM productlist WHERE sku IN :skus").bindparams(
            bindparam("skus", expanding=True))
        products = defaultdict(list)
        for raw in conn.execute(product_query, {"skus": page_skus}).mappings():
            products[raw["sku"]].append(raw)
        product_images = load_product_images(conn, page_skus)
        grades = load_product_grades(conn, page_skus)
        by_sku = defaultdict(list)
        for raw in purchases:
            if raw["order_sn"] not in signed:
                by_sku[raw["sku"]].append(raw)
        for sku in page_skus:
            cursor += 1
            sources = by_sku[sku]
            if not sources:
                continue
            product = products[sku][0] if len(products[sku]) == 1 else {}
            status, grade, grade_source = product_status(destination["sid"], sku, grades, product.get("global_tags"))
            if len(products[sku]) != 1:
                status, grade, grade_source = "待核对", "", "SKU未登记" if not products[sku] else "产品登记冲突"
            quantities = [None if quantity(raw["quantity_real"]) is None or quantity(raw["quantity_return"]) is None
                          else max(0, quantity(raw["quantity_real"]) - quantity(raw["quantity_return"])) for raw in sources]
            items.append(dict(sku=sku, product_name=product.get("product_name") or sku,
                              image_url=product_images.get(sku, ""),
                              developer=product.get("product_developer", ""), product_status=status,
                              product_grade=grade, product_status_source=grade_source,
                              estimated_quantity=None if None in quantities else sum(quantities),
                              orders=[dict(order_sn=raw["order_sn"], wid=str(raw["wid"] or ""),
                                           warehouse=raw["ware_house_name"] or "待核对", purchase_quantity=count,
                                           quantity_entry=0, synced_at=str(raw["synced_at"] or ""))
                                      for raw, count in zip(sources, quantities)],
                              status="待核签收", quantity=0, max_quantity=0))
        if len(items) >= limit or not has_more:
            break
    return dict(items=items, has_more=has_more, next_offset=cursor)


def find_available_candidates(conn, destination, signed_loader):
    """Inventory first: owned/link stock and the operator's public stock, plus signed POs."""
    required_wid = destination_warehouse(destination)
    query = text("""SELECT DISTINCT c.sku FROM cangku c
                    WHERE (c.product_valid_num > 0 OR c.product_valid_num IS NULL
                      OR TRIM(c.product_valid_num) NOT REGEXP '^[0-9]+([.][0-9]+)?$')
                      AND (c.seller_id = :sid OR COALESCE(c.seller_id, '0') IN ('', '0'))
                      AND (c.seller_id = :sid OR EXISTS (
                        SELECT 1 FROM listing target WHERE target.sid = :sid
                          AND target.is_delete = '0' AND target.local_sku = c.sku)
                        OR EXISTS (SELECT 1 FROM productlist p WHERE p.sku = c.sku
                          AND p.product_developer = :operator))
                    """
                 + (" AND c.wid=:required_wid" if required_wid else "")
                 + " AND " + operator_sku_filter(destination["operator"], "c.sku")
                 + " LIMIT 501")
    params = {**destination, "required_wid": required_wid}
    skus = {row["sku"] for row in conn.execute(query, params).mappings() if row["sku"]}
    purchases = pending_purchase_rows(conn, destination, include_operator_public=True)
    orders = sorted({row["order_sn"] for row in purchases})
    signed = signed_loader(orders) if orders else {}
    skus.update(row["sku"] for row in purchases if row["sku"] and row["order_sn"] in signed)
    if len(skus) > 500:
        raise HTTPException(422, "该店铺有货SKU超过500个，请用手动SKU分批核对")
    return sorted(skus), signed


def load_available_candidates(conn, destination, signed_loader, *, found=None, live_listings=None):
    skus, signed = find_available_candidates(conn, destination, signed_loader) if found is None else found
    if not skus:
        return []
    options = {"live_listings": live_listings} if live_listings is not None else {}
    rows = load_manual_candidates(conn, destination, skus,
                                  signed_loader=lambda orders: {sn: signed[sn] for sn in orders if sn in signed},
                                  **options)
    return [row for row in rows if row["available"] is None or row["available"] > 0
            or row["signed_available"] > 0 or (row.get("assembly_available") or 0) > 0
            or (live_listings and row["sku"].casefold() in live_listings and row.get("listing_issue"))]


def find_signed_candidates(conn, destination, signed_loader):
    """Find verified signed pending purchases and recorded warehouse entries."""
    purchases = pending_purchase_rows(conn, destination, include_entered=True)
    if not purchases:
        return [], {}
    pending_orders = sorted({row["order_sn"] for row in purchases
                             if quantity(row["quantity_entry"]) == 0
                             and quantity(row["quantity_real"]) > quantity(row["quantity_return"])})
    signed = signed_loader(pending_orders) if pending_orders else {}
    skus = sorted({row["sku"] for row in purchases
                   if row["sku"] and (row["order_sn"] in signed or quantity(row["quantity_entry"]) > 0)})
    if len(skus) > 500:
        raise HTTPException(422, "该店铺已签收及已入库SKU超过500个，请缩小范围或手动分批输入SKU")
    return skus, signed


def load_signed_candidates(conn, destination, signed_loader, *, found=None, live_listings=None):
    skus, signed = find_signed_candidates(conn, destination, signed_loader) if found is None else found
    if not skus:
        return []
    options = {"live_listings": live_listings} if live_listings is not None else {}
    rows = load_manual_candidates(conn, destination, skus,
                                  signed_loader=lambda orders: {sn: signed[sn] for sn in orders if sn in signed},
                                  include_entered=True, **options)
    result = [row for row in rows if row["signed_available"] > 0 or row["entered_quantity"] > 0
              or (row.get("assembly_available") or 0) > 0]
    for row in result:
        row["signed_queue"] = True
    return result


def allocate(candidates, selections, default_channel="", *, allow_channel_allocations=False, australia_rules=False, preview_only=False,
             allow_missing_packaging=False, summary_only=False):
    indexed = {r["key"]: r for r in candidates}
    seen, used_by_shop, stock_capacity, signed_capacity, demand_used = set(), defaultdict(int), {}, {}, defaultdict(int)
    owned_capacity, local_capacity, target_labels = {}, {}, {}
    selected, local_sources, source_groups = [], {}, {}
    for selection in selections:
        row = indexed.get(selection.key)
        channel = (getattr(selection, "channel", "") or default_channel).strip()
        identity = (selection.key, channel.casefold()) if allow_channel_allocations else selection.key
        if identity in seen or row is None or (not preview_only and row["status"] != "可发货"):
            raise HTTPException(409, "产品状态已变化或重复选择，请重新预览")
        if preview_only and not all(row.get(field) for field in ('msku', 'fnsku', 'asin')):
            raise HTTPException(422, '请先补全店铺链接，才能按手填件数预览')
        if preview_only and row['status'] in ('SKU未登记', '产品登记冲突', '目标店铺链接匹配冲突', '目标店铺待核对'):
            raise HTTPException(409, '商品或店铺身份待核对，请先核实后预览')
        seen.add(identity)
        group = selection.product_group.strip()
        if selection.key in source_groups and source_groups[selection.key] != group:
            raise HTTPException(409, "同一来源的合并品名必须一致，请重新核对渠道分配")
        source_groups[selection.key] = group
        stock_key, demand_key = (row["sku"], row["wid"]), (row["sid"], row["sku"])
        used_by_shop[(row["sid"], *stock_key)] += selection.quantity
        local_key = (row["sid"], *stock_key)
        if local_key in local_capacity and (not allow_channel_allocations or local_sources[local_key] != selection.key):
            raise HTTPException(409, "同店铺同SKU同仓重复选择，请只保留一个商品后重新预览")
        if local_key not in local_capacity:
            local_sources[local_key] = selection.key
            target_labels[local_key] = row["fnsku"]
            planned = row.get("planned_manual_quantity", 0) + row.get("planned_transfer_quantity", 0)
            base_available = row.get("allocation_available", row["available"])
            if base_available is None and row.get("manual_stock_record"):
                base_available = 0
            local_capacity[local_key] = base_available + planned if base_available is not None else None
            owned_capacity[local_key] = (row.get("owned_available") or 0) + planned
            public_unlabeled = row.get("public_unlabeled_available", local_capacity[local_key])
            public_labeled = row.get("public_labeled_available", 0)
            if public_unlabeled is not None:
                stock_capacity[(*stock_key, "")] = public_unlabeled
            if row["fnsku"] and public_labeled is not None:
                stock_capacity[(*stock_key, row["fnsku"])] = public_labeled
            signed_capacity[local_key] = (row.get("allocation_signed_available", row.get("signed_available", 0))
                                          + (row.get("assembly_available") or 0))
        demand_used[demand_key] += selection.quantity
        if not preview_only and demand_used[demand_key] > row["remaining"]:
            raise HTTPException(409, "选择数量超过当前库存及未入库签收量扣除待处理计划后的可发数，请重新预览")
        evidence = row.get("qc_evidence") or {}
        if allow_missing_packaging:
            evidence = dict(evidence)
            for field in ("length_cm", "width_cm", "height_cm", "weight_g"):
                value = evidence.get(field)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                    evidence[field] = None
        measure = cargo_measure(evidence, row["shop"], channel)
        cargo_type = measure["cargo_type"]
        if not channel:
            raise HTTPException(422, "请为每个所选SKU填写物流渠道")
        if cargo_type not in ("重货", "抛货"):
            if not allow_missing_packaging:
                raise HTTPException(422, f"{row['sku']} 缺少有效包装长宽高或单件毛重，无法自动判定重货/抛货")
            measure["cargo_type"] = "待仓库核对"
        selected.append({**row, "quantity": selection.quantity, "product_group": selection.product_group.strip(),
                         "qc_evidence": evidence, "channel": channel, **measure})
        if australia_rules:
            selected[-1]['unit_weight_g'] = evidence.get('weight_g')
        if not selected[-1]["product_group"]:
            raise HTTPException(422, "请填写合并品名")
    verified = [row for row in candidates if not row.get("manual_stock_record")]
    if not preview_only and any(row.get("assembly_evidence") and not row.get("manual_stock_record") for row in selected):
        from .assembly_guards import validate_assembly_allocations
        validate_assembly_allocations(verified, {key: sum(item["quantity"] for item in selected if item["key"] == key)
                                                 for key in {item["key"] for item in selected if not item.get("manual_stock_record")}})
    finished = {}
    for item in selected:
        if not item.get("is_combo") or item.get("manual_stock_record"):
            continue
        base = item.get("allocation_available", item.get("available")) or 0
        left = finished.setdefault(item["key"], base)
        used = min(left, item["quantity"])
        finished[item["key"]] -= used
        item["assembly_quantity"] = item["quantity"] - used
        item["requires_assembly"] = item["assembly_quantity"] > 0
    needed_labeled = defaultdict(int)
    for (sid, sku, wid), count in used_by_shop.items():
        if preview_only:
            continue
        local_key = (sid, sku, wid)
        needed = max(0, count - signed_capacity[local_key])
        if needed > local_capacity[local_key]:
            raise HTTPException(409, "选择数量超过当前仓库可用量及已签收未入库量，请重新预览")
        needed_labeled[(sku, wid, target_labels[local_key])] += max(0, needed - owned_capacity[local_key])
    needed_public = defaultdict(int)
    for (sku, wid, label), count in needed_labeled.items():
        needed_public[(sku, wid, "")] += max(0, count - stock_capacity.get((sku, wid, label), 0)) if label else count
    if any(count > stock_capacity.get(key, 0) for key, count in needed_public.items()):
        raise HTTPException(409, "选择数量超过当前仓库可用量及已签收未入库量，请重新预览")
    pools = defaultdict(lambda: defaultdict(list))
    for row in selected:
        row["source_allocation_quantity"] = used_by_shop[(row["sid"], row["sku"], row["wid"])]
        pools[(row.get("operator", ""), row["shop"], row["wid"], row["channel"])][row["product_group"]].append(row)
    from .ticket_rules import australia_batches, ticket_metrics
    tickets = []
    for (operator, shop, wid, channel), groups in sorted(pools.items()):
        australia = australia_rules and shop.upper().endswith('-AU')
        names = sorted(groups)
        batches = [names] if summary_only else australia_batches(groups) if australia else []
        if not australia and not summary_only:
            if shop.upper().endswith('-UK'):
                count = (len(names) + 11) // 12
                for index in range(count):
                    size = len(names) // (count - index)
                    batches.append(names[:size])
                    names = names[size:]
            else:
                while names:
                    size = len(names) if len(names) <= 12 else 10
                    batches.append(names[:size])
                    names = names[size:]
        for batch in batches:
            items = [r for name in batch for r in groups[name]]
            known_weight_kg = round(sum(r["quantity"] * r["unit_weight_g"] for r in items
                                        if r.get("unit_weight_g") is not None) / 1000, 3)
            missing_weight_skus = sorted({r["sku"] for r in items if r.get("unit_weight_g") is None})
            pending = sorted({r["sku"] for r in items if r["cargo_type"] == "待仓库核对"})
            gross_kg = None if any(r["qc_evidence"].get("weight_g") is None for r in items) else sum(
                r["quantity"] * r["qc_evidence"]["weight_g"] for r in items) / 1000
            volume_kg = None if any(r["volume_weight_kg"] is None for r in items) else sum(
                r["quantity"] * r["volume_weight_kg"] for r in items)
            cargo_type = "待仓库核对" if pending else ('抛货' if volume_kg > gross_kg else '重货')
            metrics = ticket_metrics(items, australia and not summary_only)
            if allow_missing_packaging and missing_weight_skus:
                metrics.update(dispatch_ready=True, dispatch_note=("毛重及起送重量" if australia else "毛重") + "待仓库最终审核")
            tickets.append(dict(ticket=f"{'发货计划' if summary_only else '方案'}-{len(tickets)+1:02d}", operator=operator, shop=shop, wid=wid,
                                **({"summary_only": True} if summary_only else {}),
                                channel=channel, cargo_type=cargo_type,
                                warehouse=items[0]["warehouse"], groups=batch,
                                group_count=len(batch), sku_count=len(items),
                                quantity=sum(r["quantity"] for r in items), items=items,
                                known_weight_kg=known_weight_kg,
                                weight_kg=None if missing_weight_skus else known_weight_kg,
                                missing_weight_skus=missing_weight_skus,
                                packaging_pending_skus=pending,
                                packaging_note=("包装长宽高或毛重待仓库核对：" + "、".join(pending) + "；不影响提交计划，仓库最终审核") if pending else "",
                                **metrics))
    return tickets


def preview_summary(tickets):
    """Summarize the validated allocations without rounding each item's weight."""
    items = [item for ticket in tickets for item in ticket["items"]]
    missing = sorted({item["sku"] for item in items if item.get("unit_weight_g") is None})
    known_weight = round(sum(item["quantity"] * item["unit_weight_g"] for item in items
                             if item.get("unit_weight_g") is not None) / 1000, 3)
    summary = dict(sku_count=len({item["sku"] for item in items}),
                   quantity=sum(item["quantity"] for item in items),
                   known_weight_kg=known_weight, weight_kg=None if missing else known_weight,
                   missing_weight_skus=missing)
    volume = [ticket.get('volume_weight_kg') for ticket in tickets]
    chargeable = [ticket.get('estimated_chargeable_weight_kg') for ticket in tickets]
    summary['volume_weight_kg'] = round(sum(volume), 3) if all(value is not None for value in volume) else None
    summary['estimated_chargeable_weight_kg'] = round(sum(chargeable), 3) if all(value is not None for value in chargeable) else None
    return summary
