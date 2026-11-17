"""See the collaboration README for environment and data scope."""
from collections import defaultdict
from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy import text

from mwkj2_api import inventory_router as inv
from mwkj2_api import puhuo_supply_alerts as supply_alerts
from restock_board.purchase_evidence import plan_refs, qty as nonneg_qty
from restock_board.shipping_status import classify_shipping_progress
from restock_board.supply_quantity_evidence import build_quantity_evidence

EXCLUDED_OPERATORS = ("数字化", "eMAG")
CHUNK = 500
SNAPSHOT_COLUMNS = (
    "shop, operator_name, asin, seller_sku, local_sku, product_name, grade, fba_available, sales_14d, "
    "suggested_air_qty, suggested_kahang_qty, suggested_sea_qty, inbound_air, inbound_sea, "
    "purchasing_qty, purchasing_signed_qty, restock_method, bridge_state, stockout_date_text, "
    "earliest_supply_text, gap_days, urgent_days, payload_json, id, snapshot_date, generated_at, "
    "daily_sales, fba_reserved, local_stock, gap_qty, suggested_total_qty"
)


def _text(value):
    return str(value or "").strip()


def _num(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _as_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def offer_key(sid, asin, seller_sku):
    return (_text(sid), _text(asin).upper(), _text(seller_sku).casefold())


def _chunks(values):
    values = sorted(values)
    for i in range(0, len(values), CHUNK):
        yield values[i:i + CHUNK]


def load_shops(conn):
    """铺货小组的店铺：店铺名 → sid、默认运营。"""
    params = {}
    teams = inv._in_clause(inv.PH_GROUPS, params, "track_team")
    rows = conn.execute(text(f"""
        SELECT sid, Shop_Name, Merchandising FROM amz_shop_list WHERE Marketing_Team IN ({teams})
    """), params).mappings().all()
    return {_text(r["Shop_Name"]).casefold(): {"sid": _text(r["sid"]), "store": _text(r["Shop_Name"]),
                                               "operator": _text(r["Merchandising"])}
            for r in rows if _text(r["sid"]) and _text(r["Shop_Name"])}


def snapshot_generated_at(conn, day):
    """这一天的建议快照几点生成的；还没生成返回 None。"""
    return conn.execute(text(f"""
        SELECT MIN(generated_at) FROM {inv.RESTOCK_SUGGESTION_TABLE} WHERE snapshot_date = :d
    """), {"d": day}).scalar()


def load_snapshot(conn, day, shops):
    """当天铺货店铺（不含数字化、eMAG）的建议快照 → {offer_key: 来源}。"""
    out = {}
    for r in _snapshot_rows(conn, day):
        shop = shops.get(_text(r["shop"]).casefold())
        if shop is None or _text(r["operator_name"]) in EXCLUDED_OPERATORS:
            continue
        payload = inv._restock_payload(r["payload_json"])
        buy = {"air": _num(r["suggested_air_qty"]), "kahang": _num(r["suggested_kahang_qty"]),
               "sea": _num(r["suggested_sea_qty"])}
        local = {"air": _num(payload.get("localAir")), "kahang": _num(payload.get("localKahang")),
                 "sea": _num(payload.get("localSea"))}
        out[offer_key(shop["sid"], r["asin"], r["seller_sku"])] = {
            "sid": shop["sid"], "store": shop["store"], "asin": _text(r["asin"]).upper(),
            "seller_sku": _text(r["seller_sku"]), "local_sku": _text(r["local_sku"]),
            "product_name": _text(r["product_name"]), "grade": _text(r["grade"]),
            "operator": _text(r["operator_name"]) or shop["operator"], "in_snapshot": True,
            "buy": buy, "buy_total": sum(buy.values()), "local": local, "local_total": sum(local.values()),
            "fba_available": _num(r["fba_available"]), "sales_14d": _num(r["sales_14d"]),
            
            "transit": _num(r["inbound_air"]) + _num(r["inbound_sea"]) + _num(payload.get("inboundUnknown")),
            "transit_unknown": _num(payload.get("inboundUnknown")),
            "buying": _num(r["purchasing_qty"]) + _num(r["purchasing_signed_qty"]),
            "purchasing_signed": _num(r["purchasing_signed_qty"]),
            "restock_method": _text(r["restock_method"]), "bridge_state": _text(r["bridge_state"]),
            "stockout_date": _text(r["stockout_date_text"]), "earliest_supply": _text(r["earliest_supply_text"]),
            "gap_days": r["gap_days"], "urgent_days": r["urgent_days"],
            "alert_kinds": [], "head_status": None, "snapshot_date": day.isoformat(),
            "quantity_evidence": build_quantity_evidence(r),
        }
    return out


def _snapshot_rows(conn, day):
    """先用日期索引取轻量ID，再按主键小批量读大JSON，避免单条整日明细查询超时。"""
    ids = list(conn.execute(text(f"""
        SELECT id FROM {inv.RESTOCK_SUGGESTION_TABLE} WHERE snapshot_date = :d
    """), {"d": day}).scalars())
    for chunk in _chunks(ids):
        params = {"d": day}
        keys = inv._in_clause(chunk, params, "track_snapshot_id")
        rows = conn.execute(text(f"""
            SELECT {SNAPSHOT_COLUMNS} FROM {inv.RESTOCK_SUGGESTION_TABLE}
            WHERE id IN ({keys}) AND snapshot_date = :d
        """), params).mappings().all()
        if len(rows) != len(chunk):
            raise RuntimeError("建议快照在读取期间发生变化，请稍后重试")
        yield from rows


def load_alerts(conn, operators, today):
    """See the collaboration README for environment and data scope."""
    rows, missing = [], []
    for operator in operators:
        try:
            rows.extend(supply_alerts.load_rows(conn, inv, sid_filter=None, operators=None, operator=operator,
                                                shop="all", today=today)["rows"])
        except HTTPException as exc:
            if exc.status_code != 503 or "没有可用等级或今日断货库存证据" not in str(exc.detail):
                raise
            missing.append({"operator": operator, "reason": _text(exc.detail)[:80]})
    return rows, missing


def merge_alerts(sources, alert_rows):
    """连续断货、二次补货开任务；头部品预警只用来标急缓；头部品「待核实」进系统问题清单。
    返回头部品「待核实」清单。"""
    pending = []
    for a in alert_rows:
        key = offer_key(a.get("sid"), a.get("asin"), a.get("sku"))
        kind = a.get("kind")
        if kind == "head":
            if a.get("status") == "待核实":
                pending.append({"store": _text(a.get("shop")), "asin": _text(a.get("asin")),
                                "seller_sku": _text(a.get("sku")), "operator": _text(a.get("operator"))})
            elif key in sources:
                sources[key]["head_status"] = a.get("status")
            continue
        if kind not in ("urgent", "second"):
            continue
        src = sources.get(key)
        if src is None:
            
            src = sources[key] = {
                "sid": _text(a.get("sid")), "store": _text(a.get("shop")), "asin": _text(a.get("asin")).upper(),
                "seller_sku": _text(a.get("sku")), "local_sku": _text(a.get("localSku")), "product_name": "",
                "grade": _text(a.get("grade")), "operator": _text(a.get("operator")), "in_snapshot": False,
                "buy": {}, "buy_total": 0, "local": {}, "local_total": 0, "fba_available": None,
                "sales_14d": 0, "transit": 0, "buying": 0, "purchasing_signed": 0, "restock_method": "",
                "bridge_state": "", "stockout_date": "", "earliest_supply": "", "gap_days": None,
                "urgent_days": None, "alert_kinds": [], "head_status": None, "snapshot_date": None,
            }
        if kind not in src["alert_kinds"]:
            src["alert_kinds"].append(kind)
    return pending


def load_purchase(conn, since_by_sku):
    """{本地SKU(小写): 最早下发日} → {本地SKU(小写): {"plans", "orders"}}。

    采购计划约 92% 不带店铺，只能按本地 SKU 认，同一本地 SKU 多店共卖时共享显示。
    作废的计划（status = -3）不算；采购单通过计划号（或关联计划 JSON）挂到计划上。"""
    out = defaultdict(lambda: {"plans": [], "orders": []})
    if not since_by_sku:
        return {}
    since = min(since_by_sku.values())
    for chunk in _chunks(since_by_sku):
        params = {"since": since}
        skus = inv._in_clause(chunk, params, "track_psku")
        for r in conn.execute(text(f"""
            SELECT plan_sn, sku, create_time, quantity_plan, status, status_text, creator_real_name
            FROM erp_purchase_plans
            WHERE sku IN ({skus}) AND status NOT IN (-3, 122, 124) AND create_time >= :since
        """), params).mappings():
            out[_text(r["sku"]).casefold()]["plans"].append({
                "plan_sn": _text(r["plan_sn"]), "created_at": r["create_time"],
                "qty": nonneg_qty(r["quantity_plan"]), "status": _text(r["status_text"]),
                "status_code": r["status"],
                "creator": _text(r["creator_real_name"])})
        for r in conn.execute(text(f"""
            SELECT i.order_sn, i.plan_sn, i.relation_purchase_plan_json, i.sku, i.quantity_real,
                   i.quantity_receive, i.quantity_entry, i.expect_arrive_time,
                   o.status_text, o.status_shipped_text, o.create_time
            FROM erp_purchase_order_items i
            JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
            WHERE i.sku IN ({skus}) AND i.is_deleted = 0 AND o.create_time >= :since
        """), params).mappings():
            refs = ({_text(r["plan_sn"])} | plan_refs(r["relation_purchase_plan_json"])) - {""}
            out[_text(r["sku"]).casefold()]["orders"].append({
                "order_sn": _text(r["order_sn"]), "plan_sns": sorted(refs),
                "purchased": nonneg_qty(r["quantity_real"]), "pending": nonneg_qty(r["quantity_receive"]),
                "entered": nonneg_qty(r["quantity_entry"]), "expect_arrive": _as_date(r["expect_arrive_time"]),
                "status": _text(r["status_text"]), "arrival_status": _text(r["status_shipped_text"]),
                "created_at": r["create_time"]})
    return dict(out)


def purchase_for_task(evidence, local_sku, opened_at):
    """这条任务的采购证据：下发当天及以后新建的采购计划，和挂在这些计划上的采购单。"""
    bucket = evidence.get(_text(local_sku).casefold()) or {}
    plans = [p for p in bucket.get("plans", [])
             if p["created_at"] and p["created_at"].date() >= opened_at.date()]
    refs = {p["plan_sn"] for p in plans}
    orders = [o for o in bucket.get("orders", []) if refs & set(o["plan_sns"])]
    return {"plans": plans, "orders": orders}


def load_shipping(conn, local_skus, since, today):
    """→ {(店铺小写, 本地SKU小写): [发货审批行]}。只取 since 以后发起、没取消没驳回的。
    进度沿用产品经营页的口径（shipping_status.classify_shipping_progress）。"""
    out = defaultdict(list)
    if not local_skus:
        return {}
    rows = []
    for chunk in _chunks(local_skus):
        params = {"since": since}
        skus = inv._in_clause(chunk, params, "track_ssku")
        rows.extend(conn.execute(text(f"""
            SELECT sd.serial_number, sd.delivery_store, sd.sku_code, sd.msku, sd.fnsku, sd.plan_quantity,
                   sd.actual_quantity, sd.delivery_date, sd.transport_channel,
                   sp.status, sp.start_time, sp.end_time, sp.transport_mode, sp.current_node,
                   sp.current_handler, sp.instance_code
            FROM sku_details sd
            JOIN shipping_process sp ON sp.serial_number = sd.serial_number
            WHERE sd.sku_code IN ({skus}) AND sp.start_time >= :since
              AND (sp.status IS NULL OR sp.status NOT IN ('CANCELED', 'REJECTED'))
        """), params).mappings().all())
    codes = defaultdict(set)
    instances = {_text(r["instance_code"]) for r in rows} - {""}
    for chunk in _chunks(instances):
        params = {}
        ids = inv._in_clause(chunk, params, "track_inst")
        for r in conn.execute(text(f"""
            SELECT instance_code, fba_code FROM amz_fba_info WHERE instance_code IN ({ids})
        """), params).mappings():
            if _text(r["fba_code"]):
                codes[_text(r["instance_code"])].add(_text(r["fba_code"]))
    for r in rows:
        store = _text(r["delivery_store"])
        progress = classify_shipping_progress(
            status=r["status"], actual_qty=r["actual_quantity"], plan_qty=r["plan_quantity"],
            delivery_date=r["delivery_date"], approved_at=r["end_time"],
            transport_mode=_text(r["transport_mode"]), transport_channel=_text(r["transport_channel"]),
            shop=store, as_of_date=today, serial_number=_text(r["serial_number"]), fnsku=_text(r["fnsku"]))
        out[(store.casefold(), _text(r["sku_code"]).casefold())].append({
            "serial": _text(r["serial_number"]), "msku": _text(r["msku"]), "status": _text(r["status"]),
            "instance_code": _text(r["instance_code"]),
            "started_at": r["start_time"], "approved_at": r["end_time"], "stage": progress["stage"],
            "label": progress["label"], "qty": progress["qty"], "eta": progress["eta"],
            "current_node": _text(r["current_node"]), "current_handler": _text(r["current_handler"]),
            "fba_codes": sorted(codes.get(_text(r["instance_code"]), ()))})
    return dict(out)


def ship_for_task(evidence, store, local_sku, seller_sku, opened_at):
    """精确关联同店铺、同 MSKU 的审批；缺 MSKU 的明细只作疑似证据。"""
    msku = _text(seller_sku).casefold()
    rows = evidence.get((_text(store).casefold(), _text(local_sku).casefold()), [])
    recent = [a for a in rows if a["started_at"] and a["started_at"].date() >= opened_at.date()]
    return {"approvals": [a for a in recent if _text(a["msku"]).casefold() == msku],
            "suspected": [a for a in recent if not _text(a["msku"])]}


def load_fba(conn, sids):
    """当前 FBA 库存 → {(sid, ASIN大写, SellerSKU小写): 库存}；在途 = 计划中 + 已发出 + 接收中。"""
    out = {}
    for chunk in _chunks(sids):
        params = {}
        ids = inv._in_clause(chunk, params, "track_fsid")
        for r in conn.execute(text(f"""
            SELECT sid, asin, seller_sku, MIN(sync_time) AS synced_at,
                   SUM(COALESCE(afn_fulfillable_quantity, 0)) AS available,
                   SUM(COALESCE(afn_inbound_working_quantity, 0) + COALESCE(afn_inbound_shipped_quantity, 0)
                       + COALESCE(afn_inbound_receiving_quantity, 0)) AS inbound
            FROM fba_v2 WHERE sid IN ({ids}) GROUP BY sid, asin, seller_sku
        """), params).mappings():
            out[offer_key(r["sid"], r["asin"], r["seller_sku"])] = {
                "available": _num(r["available"]), "inbound": _num(r["inbound"]),
                "synced_at": r["synced_at"]}
    return out
