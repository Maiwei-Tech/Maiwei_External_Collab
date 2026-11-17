"""Read current procurement facts for selected plan rows; never writes ERP or snapshots."""
from datetime import datetime, time as day_time, timedelta, timezone
import hashlib
import json
import time

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, text

from .execution_advice import TABLES
from .purchase_action_models import PurchaseAction

PLAN_PATH = "/erp/sc/routing/data/local_inventory/getPurchasePlans"
ORDER_PATH = "/erp/sc/routing/data/local_inventory/purchaseOrderList"
MAX_PAGES = 4
PAGE_LENGTH = 500
CHECK_SECONDS = 60
CHINA = timezone(timedelta(hours=8))


def stamp(value):
    """ERP and source snapshots use China local time; explicit offsets are respected."""
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str) and len(value.strip()) > 10:
        try:
            result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return result.astimezone(CHINA).replace(tzinfo=None) if result.tzinfo else result


def display_time(value):
    return value.replace(tzinfo=CHINA).isoformat(timespec="seconds") if value else None


def integer(value):
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
        return result if result >= 0 and float(value) == result else None
    except (ValueError, TypeError, OverflowError):
        return None


def refs(item):
    values = item.get("relation_purchase_plan") or []
    if not isinstance(values, list):
        raise HTTPException(503, "采购计划关联信息异常，请重新核对")
    found = {str(item.get("plan_sn") or "").strip()} - {""}
    for value in values:
        
        if isinstance(value, str) and not value.strip():
            continue
        sn = value.get("plan_sn") if isinstance(value, dict) else value
        if not isinstance(sn, str) or not sn.strip():
            raise HTTPException(503, "采购计划关联信息异常，请重新核对")
        found.add(sn.strip())
    return sorted(found)


def baseline(conn, target, offer, at):
    if str(offer.get("listing_status")) == "0" and (target.snapshot_id is not None or target.snapshot_scope is not None):
        raise HTTPException(409, "停售商品请重新打开采购计划并手填数量，不使用旧备货快照")
    if target.snapshot_id is None:
        if target.snapshot_scope is not None:
            raise HTTPException(422, "缺少备货快照编号，请重新打开采购计划")
        return datetime.combine(at.date(), day_time.min), "today"
    if target.snapshot_scope not in TABLES:
        raise HTTPException(422, "缺少备货快照来源，请重新打开采购计划")
    row = conn.execute(text(f"""SELECT shop, asin, seller_sku, local_sku, generated_at
        FROM {TABLES[target.snapshot_scope]} WHERE id=:id LIMIT 2"""),
        {"id": target.snapshot_id}).mappings().all()
    fields = {"shop": offer.get("shop_name"), "asin": offer.get("asin"),
              "seller_sku": offer.get("seller_sku"), "local_sku": offer.get("local_sku")}
    if len(row) != 1 or any(str(row[0].get(key) or "").strip().casefold() !=
                           str(value or "").strip().casefold() for key, value in fields.items()):
        raise HTTPException(409, "备货快照与当前商品不一致，请刷新建议后重新核对")
    generated = stamp(row[0]["generated_at"])
    if generated is None or generated > at:
        raise HTTPException(409, "备货快照生成时间异常，请刷新建议后重新核对")
    if at - generated > timedelta(days=7):
        raise HTTPException(409, "备货建议已超过7天，请刷新建议后重新核对")
    return generated, "snapshot"


def selected(conn, db, user, targets, resolve, plan_shops, allowed, at):
    from .purchase_plan_supply import candidates, freshness
    import sys
    supply_watermark, sync_warning, supply_error = freshness(conn, at, sys.modules[__name__])
    rows, seen = [], set()
    for target in targets:
        offer = resolve(conn, db, user, target)
        sid, sku = target.plan_sid.strip(), str(offer["local_sku"]).strip()
        if not sid.isdigit() or int(sid) <= 0 or str(int(sid)) != sid:
            raise HTTPException(422, "所选采购店铺编号无效")
        if not plan_shops(conn, sku, allowed, sid):
            raise HTTPException(422, "所选采购店铺没有该SKU的有效未删除链接")
        key = (sid, sku)
        if key in seen:
            raise HTTPException(422, "同一店铺的同一SKU只能核对一次")
        seen.add(key)
        since, kind = baseline(conn, target, offer, at)
        excluded = None
        if target.exclude_action_id:
            excluded = db.query(PurchaseAction).filter_by(id=target.exclude_action_id,
                owner_id=user.id, kind="plan").one_or_none()
            data = ((excluded.payload or {}).get("request") or {}).get("data") if excluded else None
            if (excluded is None or excluded.status not in ("prepared", "checking", "success")
                    or not isinstance(data, list) or not any(isinstance(item, dict)
                        and str(item.get("sid") or "").strip() == sid and item.get("sku") == sku for item in data)):
                raise HTTPException(409, "原采购操作与当前商品不一致，请读取原结果后重新核对")
        rows.append({"identity": {"sid": str(offer["sid"]), "asin": offer["asin"],
                     "seller_sku": offer["seller_sku"]}, "local_sku": sku, "plan_sid": sid,
                     "baseline_at": display_time(since), "baseline_kind": kind,
                     "status": "clear", "purchases": [], "since": since,
                     "excluded": excluded.id if excluded else None,
                     "supply_context": candidates(conn, db, user, offer, sid), "supply_fresh": supply_watermark is not None,
                     "sync_warning": sync_warning, "supply_error": supply_error,
                     "supply_watermark": supply_watermark})
    return rows


def live_pages(post, path, body, deadline):
    rows, total, seen = [], None, set()
    for page in range(MAX_PAGES):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HTTPException(503, "即时采购核对超时，请重新核对")
        try:
            payload = post(path, {**body, "offset": page * PAGE_LENGTH, "length": PAGE_LENGTH},
                           timeout=min(15, remaining))
        except Exception:
            payload = None
        if (not isinstance(payload, dict) or isinstance(payload.get("code"), bool)
                or payload.get("code") not in (0, "0")):
            raise HTTPException(503, "领星即时采购信息读取失败，请重新核对")
        items, count = payload.get("data"), integer(payload.get("total"))
        if (not isinstance(items, list) or len(items) > PAGE_LENGTH
                or any(not isinstance(item, dict) for item in items) or count is None
                or (total is not None and count != total)):
            raise HTTPException(503, "领星采购信息未读取完整，请重新核对")
        total = count
        for item in items:
            sn = item.get("plan_sn" if path == PLAN_PATH else "order_sn")
            if not isinstance(sn, str) or not sn.strip() or sn in seen:
                raise HTTPException(503, "采购编号缺失或分页内容发生变化，请重新核对")
            seen.add(sn)
        rows.extend(items)
        if len(rows) > total or (len(items) < PAGE_LENGTH and len(rows) != total):
            raise HTTPException(503, "领星采购信息未读取完整，请重新核对")
        if len(rows) == total:
            return rows
        if page + 1 < MAX_PAGES:
            time.sleep(1.1)
    raise HTTPException(503, "本批采购信息超出即时核对上限，请刷新建议后缩小范围")


def required_time(value, label, at):
    result = stamp(value)
    if result is None or result > at + timedelta(minutes=1):
        raise HTTPException(503, label + "时间异常，请重新核对")
    return result


def target_key(sid, sku):
    return str(sid or "").strip(), str(sku or "").strip()


def collect_live(rows, plans, orders, at):
    targets = {(row["plan_sid"], row["local_sku"]): row for row in rows}
    roots, known_plans, order_rows = {}, {}, {}
    for plan in plans:
        key = target_key(plan.get("sid"), plan.get("sku"))
        if key not in targets:
            continue
        status = integer(plan.get("status")) if str(plan.get("status")) not in ("-3", "-2") else int(plan["status"])
        if status in (-3, 124, 122):
            continue
        sn = str(plan.get("plan_sn") or "").strip()
        if status is None or not sn:
            raise HTTPException(503, "采购计划状态或编号异常，请重新核对")
        created = required_time(plan.get("create_time"), "采购计划创建", at)
        record = {"plan_sn": sn, "quantity": integer(plan.get("quantity_plan")),
                  "created_at": display_time(created), "status_text": str(plan.get("status_text") or ""), "orders": []}
        if sn in known_plans and known_plans[sn] != (key, record):
            raise HTTPException(503, "采购计划分页内容发生变化，请重新核对")
        known_plans[sn] = (key, record)
        if created > targets[key]["since"]:
            roots[(key, sn)] = record
    for order in orders:
        status = integer(order.get("status")) if str(order.get("status")) != "-1" else -1
        if status in (-1, 124, 122) or str(order.get("sub_status") or "0") == "7":
            continue
        items = order.get("item_list")
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise HTTPException(503, "采购单明细未读取完整，请重新核对")
        relevant = [item for item in items if isinstance(item, dict)
                    and target_key(item.get("sid"), item.get("sku")) in targets
                    and str(item.get("is_delete", "0")) == "0"]
        if not relevant:
            continue
        sn = str(order.get("order_sn") or "").strip()
        if status is None or not sn:
            raise HTTPException(503, "采购单状态或编号异常，请重新核对")
        created = required_time(order.get("create_time"), "采购单创建", at)
        ordered = required_time(order["order_time"], "采购下单", at) if order.get("order_time") else None
        item_ids = set()
        groups = {}
        for item in relevant:
            item_id = integer(item.get("id"))
            if item_id is None or item_id in item_ids:
                raise HTTPException(503, "采购单明细编号重复或缺失，请重新核对")
            item_ids.add(item_id)
            key = target_key(item.get("sid"), item.get("sku"))
            group = groups.setdefault(key, {"amounts": [], "refs": set()})
            group["amounts"].append(integer(item.get("quantity_real")))
            group["refs"].update(refs(item))
        for key, group in groups.items():
            quantity = None if None in group["amounts"] else sum(group["amounts"])
            detail = {"order_sn": sn, "quantity": quantity, "order_time": display_time(ordered),
                      "created_at": display_time(created),
                      "status_text": str(order.get("status_text") or "")}
            value = (detail, created, sorted(group["refs"]))
            if (key, sn) in order_rows and order_rows[(key, sn)] != value:
                raise HTTPException(503, "采购单分页内容发生变化，请重新核对")
            order_rows[(key, sn)] = value
    for (key, sn), (detail, created, linked) in order_rows.items():
        parents = [roots[(key, ref)] for ref in linked if (key, ref) in roots]
        if parents:
            
            parents[0]["orders"].append(detail)
            if len(linked) > 1:
                parents[0]["related_plan_sns"] = linked
        elif max(created, stamp(detail["order_time"]) or created) > targets[key]["since"]:
            targets[key]["purchases"].append({"plan_sn": None, "quantity": detail["quantity"],
                "created_at": display_time(created), "status_text": detail["status_text"],
                "orders": [detail], "related_plan_sns": linked})
    for (key, sn), record in roots.items():
        targets[key]["purchases"].append(record)


def portal_receipts(db, rows, seen_plans):
    conditions = [and_(func.trim(PurchaseAction.payload["request"]["data"][0]["sid"].as_string()) == row["plan_sid"],
                      PurchaseAction.payload["request"]["data"][0]["sku"].as_string() == row["local_sku"])
                  for row in rows]
    actions = db.query(PurchaseAction).filter(PurchaseAction.kind == "plan",
        PurchaseAction.status.in_(("success", "checking", "running", "unknown")),
        or_(*conditions, PurchaseAction.payload["plan_batch"].as_boolean().is_(True)),
        or_(PurchaseAction.status.in_(("checking", "running", "unknown")),
            PurchaseAction.updated_at > min(row["since"] for row in rows))).limit(501).all()
    if len(actions) > 500:
        raise HTTPException(503, "本批已有采购回执超出核对上限，请缩小范围")
    targets = {(row["plan_sid"], row["local_sku"]): row for row in rows}
    for action in actions:
        data = ((action.payload or {}).get("request") or {}).get("data")
        if not isinstance(data, list) or not data or not all(isinstance(item, dict) for item in data):
            raise HTTPException(503, "已有采购回执信息异常，请核对原操作")
        for item in data:
            row = targets.get(target_key(item.get("sid"), item.get("sku")))
            if row is None or action.id == row["excluded"]:
                continue
            if action.status in ("checking", "running", "unknown"):
                row["status"], row["note"] = "unknown", "该店铺SKU有正在提交或结果待核的采购操作，请先核实原单"
                continue
            completed = stamp(action.updated_at)
            if completed is None:
                raise HTTPException(503, "已有采购回执时间异常，请核对原操作")
            if completed <= row["since"]:
                continue
            plan_sns = (action.result or {}).get("plan_sns")
            if not isinstance(plan_sns, list) or not plan_sns or any(not isinstance(sn, str) or not sn.strip() for sn in plan_sns):
                raise HTTPException(503, "已有采购回执编号异常，请核对原操作")
            visible = {purchase["plan_sn"] for purchase in row["purchases"]}
            linked = {sn for purchase in row["purchases"] for sn in purchase.get("related_plan_sns", [])}
            if action.payload.get("plan_batch"):
                
                if not (set(plan_sns) & (visible | linked)) and not any(
                        (row["plan_sid"], row["local_sku"], sn) in seen_plans for sn in plan_sns):
                    row["purchases"].append({"plan_sn": None, "ppg_sn": action.result.get("ppg_sn"),
                        "quantity": integer(item.get("quantity_plan")), "created_at": display_time(completed),
                        "status_text": "已创建待采购批次（门户回执，单品计划号待同步）", "orders": []})
                continue
            for sn in sorted(set(plan_sns)):
                if sn in visible or sn in linked or (row["plan_sid"], row["local_sku"], sn) in seen_plans:
                    continue
                row["purchases"].append({"plan_sn": sn, "quantity": integer(item.get("quantity_plan")),
                    "created_at": display_time(completed), "status_text": "已创建待采购计划（门户回执）", "orders": []})
                visible.add(sn)


def merge_orders(created, updated):
    """An older draft may be ordered today; use both complete creation/update windows."""
    by_sn = {order["order_sn"]: order for order in created}
    for order in updated:
        previous = by_sn.get(order["order_sn"])
        if previous is not None and previous != order:
            old_time, new_time = stamp(previous.get("update_time")), stamp(order.get("update_time"))
            if old_time is None or new_time is None or old_time == new_time:
                raise HTTPException(503, "采购单在核对期间发生变化，请重新核对")
            if old_time > new_time:
                continue
        by_sn[order["order_sn"]] = order
    return list(by_sn.values())


def merge_plans(created, updated):
    by_sn = {plan["plan_sn"]: plan for plan in created}
    for plan in updated:
        previous = by_sn.get(plan["plan_sn"])
        if previous is not None and previous != plan:
            old_time, new_time = stamp(previous.get("update_time")), stamp(plan.get("update_time"))
            if old_time is None or new_time is None or old_time == new_time:
                raise HTTPException(503, "采购计划在核对期间发生变化，请重新核对")
            if old_time > new_time:
                continue
        by_sn[plan["plan_sn"]] = plan
    return list(by_sn.values())


def check(db, rows, post, at):
    from . import purchase_plan_supply as supply
    import sys
    at = stamp(at)
    body = {"start_date": min(row["since"] for row in rows).date().isoformat(), "end_date": at.date().isoformat()}
    deadline = time.monotonic() + CHECK_SECONDS
    update_start = min([row["since"] for row in rows] + [row.pop("supply_watermark") or row["since"] for row in rows])
    sids = {int(row["plan_sid"]) for row in rows}
    if any(row["supply_context"]["public"] for row in rows):
        sids.add(0)
    plans = live_pages(post, PLAN_PATH, {**body, "search_field_time": "creator_time", "sids": sorted(sids)}, deadline)
    updated_plans = live_pages(post, PLAN_PATH, {"search_field_time": "update_time", "sids": sorted(sids),
        "start_date": update_start.isoformat(sep=" ", timespec="seconds"),
        "end_date": at.isoformat(sep=" ", timespec="seconds")}, deadline)
    plans = merge_plans(plans, updated_plans)
    created_orders = live_pages(post, ORDER_PATH, {**body, "search_field_time": "create_time"}, deadline)
    updated_orders = live_pages(post, ORDER_PATH, {"search_field_time": "update_time",
        "start_date": update_start.isoformat(sep=" ", timespec="seconds"),
        "end_date": at.isoformat(sep=" ", timespec="seconds")}, deadline)
    orders = merge_orders(created_orders, updated_orders)
    collect_live(rows, plans, orders, at)
    existing_plans, existing_orders = supply.refresh([row["supply_context"] for row in rows], post, at, deadline, sys.modules[__name__])
    supply.add_evidence(rows, existing_plans + [plan for plan in plans if plan["plan_sn"] not in {item["plan_sn"] for item in existing_plans}],
        existing_orders + [order for order in orders if order["order_sn"] not in {item["order_sn"] for item in existing_orders}], at, sys.modules[__name__])
    
    seen_plans = {(str(plan.get("sid") or "").strip(), str(plan.get("sku") or "").strip(),
                   str(plan.get("plan_sn") or "").strip()) for plan in plans + existing_plans}
    portal_receipts(db, rows, seen_plans)
    for row in rows:
        row.pop("since")
        row.pop("excluded")
        for purchase in row["purchases"]:
            purchase["orders"].sort(key=lambda item: item["order_sn"])
        row["purchases"].sort(key=lambda item: (item["created_at"] or "", item["plan_sn"] or "", json.dumps(item["orders"], sort_keys=True)))
        if row["status"] != "unknown":
            row["status"] = "existing" if row["purchases"] else "clear"
        if any(purchase["quantity"] is None or any(order["quantity"] is None for order in purchase["orders"]) for purchase in row["purchases"]):
            row["status"], row["note"] = "unknown", "已有采购数量待核，请先核实原单"
        row["fingerprint"] = hashlib.sha256(json.dumps(row, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
    return {"checked_at": display_time(at), "source": "lingxing_live", "rows": rows}
