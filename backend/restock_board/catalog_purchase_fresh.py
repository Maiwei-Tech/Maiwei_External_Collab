"""Read-through for verified registrations missing from the external product mirror."""
from collections import defaultdict
import re

from fastapi import HTTPException
from sqlalchemy import bindparam, text


def load(conn, db, user, skus):
    from . import catalog_purchase_source as source
    wanted = list(dict.fromkeys(skus))
    if not wanted or len(wanted) > 100 or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,99}", sku) for sku in wanted):
        return []
    registrations = source.registration_context(db, wanted)
    names = set(source.product_developer_scope_names(user, db))
    full = source.listing_access._has_full_product_read_scope(user)
    candidates = {}
    for sku in wanted:
        values = registrations.get(sku, [])
        if not values or any(row.get("pending_registration") for row in values):
            continue
        identities = {(row.get("product_id"), row.get("requester")) for row in values}
        if len(identities) != 1:
            continue
        product_id, owner = next(iter(identities))
        if type(product_id) is int and product_id > 0 and (full or owner in names):
            candidates[sku] = product_id
    if not candidates:
        return []
    masters = conn.execute(text("""SELECT sku,lingxing_product_id,developer,source_json,main_image_url
        FROM listing_product_master WHERE sku IN :skus LIMIT 101""").bindparams(bindparam("skus", expanding=True)),
        {"skus": list(candidates)}).mappings().all()
    by_sku = defaultdict(list)
    for row in masters:
        by_sku[row["sku"]].append(row)
    candidates = {sku: product_id for sku, product_id in candidates.items()
        if len(by_sku[sku]) == 1 and by_sku[sku][0]["lingxing_product_id"] == product_id}
    if not candidates:
        return []
    from .purchase_action_router import post_lingxing
    response = post_lingxing("/erp/sc/routing/data/local_inventory/productList",
        {"offset": 0, "length": 100, "sku_list": list(candidates)})
    rows = response.get("data") if isinstance(response, dict) else None
    if (not isinstance(response, dict) or type(response.get("code")) is bool or response.get("code") not in (0, "0")
            or not isinstance(rows, list) or type(response.get("total")) is not int or response["total"] != len(rows)):
        raise HTTPException(503, "商品已完成录入，商品镜像同步中；领星实时核验暂不可用，请稍后刷新")
    found = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("sku") not in candidates or row.get("sku") in found or row.get("id") != candidates[row["sku"]]:
            raise HTTPException(409, "已录入商品的领星ID或SKU发生变化，请核实商品登记")
        master = by_sku[row["sku"]][0]
        found[row["sku"]] = {**row, "product_id": row["id"], "local_sku": row["sku"],
            "pic_url": row.get("pic_url") or master["main_image_url"],
            "master_product_id": master["lingxing_product_id"], "master_developer": master["developer"],
            "source_json": master["source_json"], "_live_registration": True}
    if set(found) != set(candidates):
        raise HTTPException(409, "商品录入记录已完成，但领星当前商品未完整找到，请核实原登记")
    return list(found.values())
