"""Shared signed materials and legacy reservations for unassembled draft sets."""
from collections import defaultdict, deque
from decimal import Decimal, InvalidOperation
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import bindparam, inspect, text
from sqlalchemy.exc import SQLAlchemyError


def _integer(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return int(number) if number.is_finite() and number >= 0 and number == int(number) else None
    except (ValueError, TypeError, InvalidOperation):
        return None


def _resource_map(resources):
    records = resources.values() if isinstance(resources, dict) else resources
    result = {}
    for resource in records or []:
        key = resource.get("key")
        if not key or _integer(resource.get("quantity")) is None:
            raise ValueError("Invalid signed material resource")
        if key in result and any(result[key].get(field) != resource.get(field)
                                 for field in ("sku", "wid", "sid", "quantity")):
            raise ValueError("Conflicting signed material resource")
        result[key] = resource
    return result


def _fits(resources, demands):
    """Integer max-flow keeps each alternative PO subset within its own supply."""
    edges = defaultdict(dict)

    def edge(start, end, capacity):
        edges[start][end] = edges[start].get(end, 0) + capacity
        edges[end].setdefault(start, 0)

    total = 0
    for key, resource in resources.items():
        edge("source", ("resource", key), _integer(resource["quantity"]))
    for index, demand in enumerate(demands):
        count = _integer(demand.get("units", demand.get("quantity")))
        keys = set(demand.get("resource_keys") or []) & resources.keys()
        if demand.get("unknown") or count is None or (count and not keys):
            return False
        total += count
        edge(("demand", index), "sink", count)
        for key in keys:
            edge(("resource", key), ("demand", index), count)
    flow = 0
    while flow < total:
        previous, queue = {"source": None}, deque(["source"])
        while queue and "sink" not in previous:
            start = queue.popleft()
            for end, capacity in edges[start].items():
                if capacity > 0 and end not in previous:
                    previous[end] = start
                    queue.append(end)
        if "sink" not in previous:
            return False
        amount, node = total - flow, "sink"
        while previous[node] is not None:
            start = previous[node]
            amount = min(amount, edges[start][node])
            node = start
        node = "sink"
        while previous[node] is not None:
            start = previous[node]
            edges[start][node] -= amount
            edges[node][start] += amount
            node = start
        flow += amount
    return True


def _protected_fits(resources, reservations, demands):
    
    
    for hold in reservations:
        scopes = {frozenset(demand["resource_keys"]) for demand in demands
                  if set(demand["resource_keys"]) & set(hold.get("resource_keys") or [])}
        if len(scopes) > 1:
            
            
            
            return False
    for demand in demands:
        keys = set(demand["resource_keys"]) & resources.keys()
        capacity = sum(resources[key]["quantity"] for key in keys)
        protected = 0
        for hold in reservations:
            overlap = keys & set(hold.get("resource_keys") or [])
            if not overlap:
                continue
            units = _integer(hold.get("units", hold.get("quantity")))
            if hold.get("unknown") or units is None:
                return False
            protected += min(units, sum(resources[key]["quantity"] for key in overlap))
        if demand["units"] > max(0, capacity - protected):
            return False
    return _fits(resources, [*reservations, *demands])


def _assembly_demands(plans, count):
    recipes, sources, quotas = set(), defaultdict(set), {}
    for plan in plans or []:
        maximum, quota = _integer(plan.get("max_sets")), _integer(plan.get("pp_quantity"))
        if maximum is None or quota is None:
            raise ValueError("Unverified assembly plan")
        name = plan.get("plan_sn")
        if not name or (name in quotas and quotas[name][0] != quota):
            raise ValueError("Conflicting assembly plan quota")
        previous = quotas.get(name, (quota, 0))
        quotas[name] = (quota, previous[1] + maximum)
        recipe = []
        for material in plan.get("materials") or []:
            sku, rate = material.get("sku"), _integer(material.get("rate"))
            if not sku or not rate:
                raise ValueError("Unverified assembly recipe")
            recipe.append((sku, rate))
            if maximum:
                sources[sku].update(material.get("resource_keys") or [])
        if not recipe or len({sku for sku, _ in recipe}) != len(recipe):
            raise ValueError("Conflicting assembly recipe")
        recipes.add(tuple(sorted(recipe)))
    if len(recipes) != 1 or count > sum(min(quota, maximum) for quota, maximum in quotas.values()):
        raise ValueError("Assembly quantity exceeds verified plans")
    return [{"units": count * rate, "resource_keys": sorted(sources[sku])}
            for sku, rate in next(iter(recipes))]


def validate_assembly_allocations(rows, selected_quantities):
    """Validate fresh rows after channels have been aggregated by row key."""
    indexed = {row["key"]: row for row in rows}
    resources, reservations, demands = {}, {}, []
    try:
        shared_finished = defaultdict(list)
        for key, count in selected_quantities.items():
            row = indexed.get(key)
            if row and row.get("is_combo"):
                shared_finished[(row["sku"], row["wid"])].append((row, count))
        for group in shared_finished.values():
            if len({row["sid"] for row, _ in group}) < 2:
                continue
            own, labeled = {}, {}
            public = 0
            for row, _ in group:
                own[row["sid"]] = _integer(row.get("owned_available")) or 0
                public = max(public, _integer(row.get("public_unlabeled_available")) or 0)
                label = row.get("fnsku") or ""
                labeled[label] = max(labeled.get(label, 0), _integer(row.get("public_labeled_available")) or 0)
            if (public or sum(labeled.values())) and any((_integer(row.get("assembly_available")) or 0) > 0 for row, _ in group):
                finished = sum(own.values()) + public + sum(labeled.values())
                if sum(count for _, count in group) > finished:
                    raise HTTPException(409, "待组装组合品请按店铺分别核对出草稿")
        valid = [resource for row in rows for field in ("assembly_resources", "signed_resources")
                 for resource in row.get(field) or [] if _integer(resource.get("quantity")) is not None]
        resources = _resource_map(valid)
        assembly_keys = {key for row in rows for plan in row.get("assembly_evidence") or []
                         for material in plan.get("materials") or [] for key in material.get("resource_keys") or []}
        for row in rows:
            for reservation in row.get("assembly_reservations") or []:
                key = reservation.get("key")
                if not key or (key in reservations and reservations[key] != reservation):
                    raise ValueError("Conflicting material reservation")
                reservations[key] = reservation
        for key, count in selected_quantities.items():
            row = indexed.get(key)
            count = _integer(count)
            if row is None or count is None:
                raise ValueError("Invalid selected material quantity")
            finished = _integer(row.get("allocation_available", row.get("available")))
            if finished is None:
                raise ValueError("Unverified finished inventory")
            needed = max(0, count - finished)
            if not needed:
                continue
            if row.get("is_combo"):
                capacity = _integer(row.get("assembly_available"))
                if capacity is None or needed > capacity:
                    raise ValueError("Assembly quantity exceeds verified supply")
                demands.extend(_assembly_demands(row.get("assembly_evidence"), needed))
            else:
                keys = [resource["key"] for resource in row.get("signed_resources") or []]
                shared = set(keys) & assembly_keys
                if shared:
                    demands.append({"units": needed, "resource_keys": keys})
        
        
        if not demands:
            return
        active_keys = {key for demand in demands for key in demand["resource_keys"]}
        holds = [hold for hold in reservations.values() if active_keys & set(hold.get("resource_keys") or [])]
        if not _protected_fits(resources, holds, demands):
            raise ValueError("Shared materials are insufficient or reserved")
    except (KeyError, TypeError, ValueError):
        raise HTTPException(409, "待组装子件签收量不足、已被计划占用或来源待核，请重新核对后预览")


def _unavailable(supply):
    supply["reservations"] = []
    for item in supply.get("items") or []:
        item.update(assembly_quantity=None, status="待核对", reservations=[])
        item.setdefault("issues", []).append("组合子件计划占用来源暂不可核实")
    return supply


def protect_assembly_resources(conn, supply, destination):
    """Protect legacy child/related-parent plans without assigning a PO to them."""
    try:
        return _protect_assembly_resources(conn, supply, destination)
    except (SQLAlchemyError, KeyError, TypeError, ValueError):
        
        return _unavailable(supply)


def _protect_assembly_resources(conn, supply, destination):
    from .service import _WAREHOUSE_TASKS_SQL, pending_reservation, recent_plan

    supply["reservations"] = []
    if not supply.get("available") or not supply.get("resources"):
        return supply
    invalid = {resource.get("key") for resource in supply["resources"]
               if _integer(resource.get("quantity")) is None}
    for item in supply.get("items") or []:
        if invalid & set(item.get("resource_keys") or []):
            item.update(assembly_quantity=None, status="待核对")
            item.setdefault("issues", []).append("子件采购来源数量待核对")
    resources = _resource_map([resource for resource in supply["resources"] if resource.get("key") not in invalid])
    if not resources:
        return supply
    child_skus = sorted({resource["sku"] for resource in resources.values()})
    query = text("""SELECT /*+ MAX_EXECUTION_TIME(8000) */ p.sku AS parent_sku,
        i.sku AS child_sku, i.group_rate_count AS rate
        FROM process_plan p JOIN process_plan_item i ON i.ptp_id=p.ptp_id
        LEFT JOIN erp_purchase_plans pp ON pp.plan_sn=p.purchase_plan_sn
        WHERE i.sku IN :children AND (p.status IS NULL OR p.status<>4)
          AND (pp.status IS NULL OR pp.status<>-3) LIMIT 10001""").bindparams(bindparam("children", expanding=True))
    recipes = defaultdict(lambda: defaultdict(set))
    related = list(conn.execute(query, {"children": child_skus}).mappings())
    if len(related) > 10000:
        raise HTTPException(422, "组合品关联加工计划过多，请缩小产品范围")
    for record in related:
        if record["parent_sku"] and record["child_sku"]:
            recipes[record["parent_sku"]][record["child_sku"]].add(_integer(record["rate"]))
    
    
    columns = {column["name"] for column in inspect(conn).get_columns("productlist")}
    if "sku_list" in columns:
        conditions = " OR ".join(f"sku_list LIKE :child_{index}" for index in range(len(child_skus)))
        query = text(f"SELECT /*+ MAX_EXECUTION_TIME(8000) */ sku,sku_list FROM productlist WHERE is_combo=1 AND ({conditions}) LIMIT 10001")
        catalogue = list(conn.execute(query, {f"child_{index}": f"%{sku}%" for index, sku in enumerate(child_skus)}).mappings())
        if len(catalogue) > 10000:
            raise HTTPException(422, "组合品档案过多，请缩小产品范围")
        for product in catalogue:
            children = {sku.strip() for sku in str(product["sku_list"] or "").split(",")} & set(child_skus)
            for child in children:
                if child not in recipes[product["sku"]]:
                    recipes[product["sku"]][child].add(None)
    parent_skus = set(recipes)
    line_id = "sd.id" if "id" in {column["name"] for column in inspect(conn).get_columns("sku_details")} else "NULL"
    query = text(f"""SELECT {line_id} AS line_id,sd.serial_number,sd.sku_code,sd.delivery_store,
        sd.plan_quantity,sd.actual_quantity,sd.delivery_date,sp.start_time,sp.status,
        sp.current_node,{_WAREHOUSE_TASKS_SQL}
        FROM sku_details sd LEFT JOIN shipping_process sp ON sp.serial_number=sd.serial_number
        WHERE sd.sku_code IN :skus
          AND (sp.status IS NULL OR UPPER(sp.status) NOT IN ('APPROVED','CANCELED','REJECTED'))
        LIMIT 10001""").bindparams(bindparam("skus", expanding=True))
    plans = list(conn.execute(query, {"skus": sorted(parent_skus | set(child_skus))}).mappings())
    if len(plans) > 10000:
        raise HTTPException(422, "关联子件未执行计划过多，请缩小产品范围")
    normalize = lambda value: str(value or "").strip().casefold()
    holds = {}
    for index, plan in enumerate(plans):
        units = pending_reservation(plan)
        if units == 0:
            continue
        own = normalize(plan["delivery_store"]) == normalize(destination["name"])
        dated = recent_plan(plan)
        for wid in sorted({str(resource["wid"]) for resource in resources.values()}):
            recipe = {plan["sku_code"]: {1}} if plan["sku_code"] in child_skus else recipes.get(plan["sku_code"], {})
            for child, rates in recipe.items():
                keys = sorted(key for key, resource in resources.items()
                              if resource["sku"] == child and str(resource["wid"]) == wid
                              and (resource.get("public") or (own and str(resource.get("sid")) == str(destination["sid"]))))
                if not keys:
                    continue
                rate = max(rates) if rates and None not in rates and all(rates) else None
                unknown = units is None or rate is None or not dated or str(plan["status"] or "").upper() != "PENDING"
                identity = plan["line_id"] if plan["line_id"] is not None else index
                key = hashlib.sha256(json.dumps([identity, plan["serial_number"], plan["sku_code"], child, wid]).encode()).hexdigest()
                hold = dict(key=key, units=None if unknown else units * rate,
                            resource_keys=keys, unknown=unknown)
                
                
                holds[key] = (hold, own and dated, plan["sku_code"])
    supply["reservations"] = [value[0] for value in holds.values()]
    for item in supply.get("items") or []:
        plan_keys = {key for plan in item.get("plans") or [] for material in plan.get("materials") or []
                     for key in material.get("resource_keys") or []}
        relevant = [(hold, own, parent) for hold, own, parent in holds.values()
                    if plan_keys & set(hold["resource_keys"])]
        item["reservations"] = [hold for hold, _, _ in relevant]
        item["resource_keys"] = sorted(plan_keys | {key for hold, _, _ in relevant for key in hold["resource_keys"]})
        if relevant:
            item.setdefault("issues", []).append("已有计划缺仓/货源锚点，各仓保守保护；子件配套后仍待仓库组装，装箱前核实实物")
        maximum = _integer(item.get("assembly_quantity"))
        if maximum is None:
            continue
        other_holds = [hold for hold, own, parent in relevant if not (own and parent == item["sku"])]
        if any(hold["unknown"] for hold in other_holds):
            item["assembly_quantity"], item["status"] = None, "待核对"
            item.setdefault("issues", []).append("关联子件的未执行计划来源或数量待核对")
            continue
        low, high = 0, maximum
        while low < high:
            mid = (low + high + 1) // 2
            demands = _assembly_demands(item.get("plans"), mid)
            if _protected_fits(resources, other_holds, demands):
                low = mid
            else:
                high = mid - 1
        item["assembly_quantity"] = low
    return supply
