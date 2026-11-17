"""Build source proposals from fresh candidates; never guess physical consumption."""
from fastapi import HTTPException

from .service import quantity, signed_unentered


def source_identity(source):
    return (source["kind"], str(source.get("order_sn") or ""), str(source.get("item_id") or ""))


def propose_items(rows, selections, purchases, signed_orders, default_channel=""):
    indexed = {row["key"]: row for row in rows}
    selected = {}
    for selection in selections:
        choice = selection.model_dump() if hasattr(selection, "model_dump") else selection
        row = indexed.get(choice["key"])
        if row is None:
            raise HTTPException(409, "选品范围已变化，请重新查询")
        channel = choice.get("channel") or default_channel
        key = choice["key"]
        if key not in selected:
            selected[key] = {**{name: row.get(name, "") for name in (
                "key", "sku", "product_name", "msku", "fnsku", "wid", "warehouse")},
                "product_group": choice["product_group"], "quantity": 0, "channels": []}
        item = selected[key]
        if item["product_group"] != choice["product_group"]:
            raise HTTPException(422, "同一产品的合并品名不一致")
        if any(part["channel"] == channel for part in item["channels"]):
            raise HTTPException(422, "同一产品的发货方式重复")
        item["quantity"] += choice["quantity"]
        if item["quantity"] > 1000000:
            raise HTTPException(422, "单项件数不能超过100万")
        item["channels"].append({"channel": channel, "quantity": choice["quantity"]})
    for item in selected.values():
        row = indexed[item["key"]]
        item["channel"] = " / ".join(part["channel"] or "待确认" for part in item["channels"])
        stock = quantity(row.get("available"))
        options = [{"kind": "warehouse", "order_sn": "", "item_id": "", "available_quantity": stock}]
        seen = set()
        for purchase in purchases:
            if (purchase["sku"] != item["sku"] or str(purchase.get("wid") or "") != str(item["wid"])
                    or (purchase["order_sn"], str(purchase["item_id"])) in seen):
                continue
            seen.add((purchase["order_sn"], str(purchase["item_id"])))
            count = signed_unentered([purchase], signed_orders)
            if count:
                options.append({"kind": "signed", "order_sn": purchase["order_sn"],
                                "item_id": str(purchase["item_id"]), "available_quantity": count})
        remaining = item["quantity"]
        for source in options:
            source["quantity"] = min(remaining, source["available_quantity"] or 0)
            remaining -= source["quantity"]
        options.append({"kind": "pending", "order_sn": "", "item_id": "", "quantity": remaining,
                        "available_quantity": None})
        item["sources"] = options
        if len(options) > 100:
            raise HTTPException(422, "单项采购来源超过100批，请先核查采购记录后分批保存")
    if len(selected) > 500:
        raise HTTPException(422, "单批最多保存500项选货清单，请分批操作")
    return list(selected.values())


def confirm_sources(proposals, submitted):
    supplied = {item.key: item for item in submitted}
    if len(supplied) != len(submitted) or set(supplied) != {item["key"] for item in proposals}:
        raise HTTPException(422, "请完整确认本次选品的来源，不能重复产品行")
    used = {}
    for item in proposals:
        options = {source_identity(source): source for source in item["sources"]}
        result, seen = [], set()
        for source in supplied[item["key"]].sources:
            identity = source_identity(source.model_dump())
            if identity not in options or identity in seen:
                raise HTTPException(409, "采购来源已变化或重复，请重新查看清单")
            seen.add(identity)
            current = dict(options[identity], quantity=source.quantity)
            if current["kind"] != "pending":
                
                source_key = (item["sku"], str(item["wid"]), *identity)
                used[source_key] = used.get(source_key, 0) + source.quantity
                if used[source_key] > (current["available_quantity"] or 0):
                    raise HTTPException(409, "确认的来源件数超过当前可关联数量，请重新核查")
            if source.quantity:
                result.append(current)
        if sum(source["quantity"] for source in result) != item["quantity"]:
            raise HTTPException(422, "来源件数合计必须等于本次件数，不足部分请标记待核")
        item["sources"] = result
    return proposals
