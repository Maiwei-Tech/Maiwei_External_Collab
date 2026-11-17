"""无操作号的创建核实：只读 Amazon，空列表不是未创建的证明。"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone

from fba_inbound.plan_parser import TransportKind, parse_fba_plan
from fba_invoice import storage

from .errors import AutomationError


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _address(value):
    return {k: str(v).strip() for k, v in value.items() if v is not None and str(v).strip()}


def _items(values):
    result = []
    for item in values:
        sku, quantity = item.get("msku"), item.get("quantity")
        if not isinstance(sku, str) or not sku.strip() or type(quantity) is not int or quantity <= 0:
            raise ValueError("Amazon 商品明细不完整")
        result.append((sku, quantity))
    if not result or len({v[0] for v in result}) != len(result):
        raise ValueError("Amazon 商品明细为空或重复")
    return sorted(result)


def evidence(body):
    return {"name": body["name"], "marketplaces": sorted(body["destinationMarketplaces"]),
            "addressHash": _digest(_address(body["sourceAddress"])), "itemsHash": _digest(_items(body["items"]))}


def expected(row, step):
    saved = (step["response"] or {}).get("createEvidence")
    if saved:
        return saved
    
    content = storage.resolve_plan(row["plan_file"]).read_bytes()
    if hashlib.sha256(content).hexdigest() != row["file_sha256"]:
        raise AutomationError("INPUT_FILE_CHANGED", "原件摘要不符，不能核实原创建请求", unknown=True)
    inputs = row["inputs"]
    channel = inputs.get("logistics")
    plan = parse_fba_plan(content, row["filename"], minimum_ship_date=date.fromisoformat(inputs["shipDate"]),
                          fallback_transport=TransportKind(channel["transportKind"]) if channel else None,
                          fallback_ship_date=date.fromisoformat(inputs["shipDate"]))
    if plan.shop_name != row["shop_name"] or plan.fingerprint != row["plan_fingerprint"]:
        raise AutomationError("INPUT_PLAN_CHANGED", "原件与原任务不一致，不能核实", unknown=True)
    return evidence({"name": plan.service_order or f"{plan.shop_name}-{plan.fingerprint[:12]}",
                     "destinationMarketplaces": [inputs["shopAuth"]["marketplaceId"]],
                     "sourceAddress": inputs["sourceAddress"],
                     "items": [{"msku": i.msku, "quantity": i.actual_quantity} for i in plan.items]})


def inspect(client, row, step, heartbeat):
    """每次核实完整分页；身份、时间、地址、全部商品数量一致才采用。"""
    target = expected(row, step)
    if target["marketplaces"] != [row["inputs"]["shopAuth"]["marketplaceId"]]:
        raise ValueError("原请求站点不一致")
    
    stamp = step["created_at"].replace(tzinfo=timezone(timedelta(hours=8)))
    start, end = stamp - timedelta(minutes=2), stamp + timedelta(minutes=10)
    plans = client.list_recovery_plans(heartbeat=heartbeat)
    known_id = (step["response"] or {}).get("inboundPlanId") or row["inputs"].get("inboundPlanId")
    if known_id and not any(p.get("inboundPlanId") == known_id for p in plans):
        
        heartbeat()
        plans.append(client.get_inbound_plan(known_id))
    candidates, matches, seen = [], [], set()
    for summary in plans:
        plan_id = summary.get("inboundPlanId")
        created = datetime.fromisoformat(summary["createdAt"].replace("Z", "+00:00"))
        if not plan_id or created.tzinfo is None or not isinstance(summary.get("name"), str):
            raise ValueError("Amazon 计划列表缺少身份或时间")
        if plan_id in seen:
            raise ValueError("Amazon 分页包含重复计划，不能确认查询完整性")
        seen.add(plan_id)
        same_name = summary["name"] == target["name"]
        if not same_name and not start <= created <= end:
            continue
        heartbeat()
        plan = client.get_inbound_plan(plan_id)
        actual = evidence({"name": plan["name"], "destinationMarketplaces": plan["marketplaceIds"],
                           "sourceAddress": plan["sourceAddress"],
                           "items": client.list_inbound_plan_items(plan_id, heartbeat=heartbeat)})
        same_goods = actual["itemsHash"] == target["itemsHash"] and actual["marketplaces"] == target["marketplaces"]
        if not same_name and not same_goods:
            continue
        candidates.append(plan_id)
        if (plan.get("inboundPlanId") == plan_id and actual == target and start <= created <= end
                and plan.get("createdAt") == summary["createdAt"] and plan.get("status") == "ACTIVE"
                and all(plan.get(k) == [] for k in ("shipments", "packingOptions", "placementOptions"))):
            matches.append(plan_id)
    base = {"stepId": step["id"], "attempt": step["attempt"], "requestHash": step["request_hash"],
            "expectedName": target["name"], "candidateIds": candidates, "listedCount": len(plans)}
    if len(matches) == len(candidates) == 1:
        return {**base, "state": "MATCHED", "planId": matches[0],
                "message": f"已核对原计划 {matches[0]} 的站点、时间、地址和全部商品数量；可重试继续该计划。"}
    if candidates:
        return {**base, "state": "BLOCKED", "message":
                "查到可能关联的 Amazon 计划，但无法唯一确认未继续处理的原计划。请核对这些计划，当前不允许重新创建：" + "、".join(candidates[:10])}
    return {**base, "state": "NOT_FOUND", "message":
            f"已读取 Amazon 计划，未找到「{target['name']}」或同期相同商品的计划。"
            "查询无结果不能证明未创建；请核对该店铺卖家后台的入仓计划和货件，确认本票未创建后再恢复。"}
