"""Read authorized shipment evidence; only an explicit refresh can request a paid trace."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
import logging
import re
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from listing.services.artwork_deadline_purchase import _time
from ops_opening.artwork_stock_trace import cached_stock_traces
from purchase_warehouse.receiving.models import WarehousePackage
from restock_board import purchase_actions as api
from restock_board.purchase_action_models import PurchaseAction, PurchaseTraceCache


log = logging.getLogger(__name__)
_LIMIT = 200
_REFRESH_LIMIT = 3
_MAX_EVENTS = 60
_WAYBILL = re.compile(r"[A-Z0-9-]{6,100}")
_STAGES = (
    ("exception", ("拒收", "退回", "退件", "退货", "拒签", "派送失败", "投递失败", "问题件", "异常件", "破损", "遗失",
                   "派送异常", "地址有误", "联系不上", "无法联系", "清关异常")),
    ("out_for_delivery", ("正在派送", "派送中", "正在派件", "派件中", "正在为您派件", "正在为您派送",
                          "正在为您配送", "正在配送", "正在投递", "安排派送", "开始派送")),
    ("transit", ("运输中", "转运中心", "分拨中心", "集散中心", "运输途中", "发往", "已到达", "已发出",
                 "发出", "已离开", "运往", "到达【", "到达[", "到达（", "到达(")),
    ("pickup", ("已揽收", "已揽件", "完成揽收", "已取件", "揽件成功", "已收件", "已完成揽件", "上门取件成功")),
)


def normalized_events(history):
    """Return safe stage + Shanghai time only; descriptions can contain a delivery address or phone."""
    found = []
    if not isinstance(history, list):
        return found
    for event in history[:_MAX_EVENTS]:
        if not isinstance(event, dict):
            continue
        at = _time(event.get("time"))
        description = str(event.get("description") or event.get("desc") or "")
        stage = next((name for name, words in _STAGES if any(w in description for w in words)), None)
        if at and stage:
            found.append((stage, at))
    return sorted(set(found), key=lambda pair: pair[1])


def load_trace_targets(conn, candidates, links):
    """Require an unambiguous PO item and waybill, never allocate a multi-item shipment by its header."""
    if not candidates:
        return {}
    roots = defaultdict(list)
    for key, skus in links.lines.items():
        for sku in skus & candidates.keys():
            roots[sku].append(key)
    targets = {sku: {"trace_reason": "ambiguous_package"} for sku in candidates}
    singles = {keys[0][0]: sku for sku, keys in roots.items()
               if len(keys) == 1 and not candidates[sku]["is_combo"]}
    if len(singles) > _LIMIT:
        for sku in singles.values():
            targets[sku] = {"trace_reason": "unavailable"}
        return targets
    if not singles:
        return targets
    sql = text("""SELECT /*+ MAX_EXECUTION_TIME(3500) */ i.order_sn, i.item_id,i.sku,i.wid,o.order_time,
              l.logistics_company,l.logistics_order_no FROM erp_purchase_order_items i
          JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
          LEFT JOIN erp_purchase_order_logistics l ON l.order_sn=i.order_sn AND l.is_deleted=0
          WHERE i.order_sn IN :orders AND i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0
          LIMIT 2001""").bindparams(bindparam("orders", expanding=True))
    rows = conn.execute(sql, {"orders": sorted(singles)}).mappings().all()
    if len(rows) > 2000:
        for sku in singles.values():
            targets[sku] = {"trace_reason": "unavailable"}
        return targets
    by_order = defaultdict(list)
    for row in rows:
        by_order[row["order_sn"]].append(row)
    for order, sku in singles.items():
        rows = by_order[order]
        tracks = {(str(r["logistics_company"] or "").strip(), str(r["logistics_order_no"] or "").strip().upper())
                  for r in rows if r["logistics_order_no"]}
        if not rows:
            continue
        if not tracks:
            targets[sku] = {"trace_reason": "no_waybill"}
            continue
        if (len(tracks) != 1 or {(r["sku"], r["item_id"]) for r in rows} != {(sku, roots[sku][0][1])}):
            continue
        company, number = tracks.pop()
        if not _WAYBILL.fullmatch(number) or not company:
            targets[sku] = {"trace_reason": "unavailable"}
            continue
        targets[sku] = {"trace_target": {"order_sn": order, "tracking": number, "company": company,
                                         "warehouse": rows[0]["wid"], "ordered_at": _time(rows[0]["order_time"])}}
    return targets


def _project(result, target, now):
    checked = _time(result.get("queried_at"))
    base = {"trace_carrier": target["carrier"], "trace_company": target["company"], "trace_warehouse": target["warehouse"],
            "trace_waybill_tail": target["tracking"][-4:], "trace_checked_at": checked}
    if not checked or checked > now or checked < target["ordered_at"]:
        return {**base, "trace_reason": "stale"}
    status = result.get("status")
    if status == 'signed' and not api.logistics.confirmed(result):
        return {**base, 'trace_reason': 'unavailable'}
    if status in {"signed", "warehouse_received"}:
        at = _time(result.get("signed_at") or result.get("received_at"))
        if at and target["ordered_at"] <= at <= now:
            if status == "warehouse_received" and result.get("arrival_status") != "normal":
                return {**base, "trace_reason": "exception", "trace_stage": "exception", "trace_stage_at": at}
            return {**base, "trace_reason": "signed", "trace_stage": "signed", "trace_stage_at": at}
        return {**base, "trace_reason": "unavailable"}
    if status != "not_confirmed":
        return {**base, "trace_reason": "unavailable"}
    if now - checked >= timedelta(hours=2):
        return {**base, "trace_reason": "stale"}
    history = result.get("history") or []
    if not isinstance(history, list) or not history or not isinstance(history[0], dict):
        return {**base, "trace_reason": "unavailable"}
    
    events = normalized_events(history[:1])
    if not events:
        return {**base, "trace_reason": "unavailable"}
    stage, at = events[-1]
    if not target["ordered_at"] <= at <= now or now - at > timedelta(hours=72):
        return {**base, "trace_reason": "stale"}
    latest = at
    for previous in history[1:_MAX_EVENTS]:
        older = normalized_events([previous])
        if not older or older[0][0] != stage or not target["ordered_at"] <= older[0][1] <= at:
            break
        at = older[0][1]
    return {**base, "trace_reason": "exception" if stage == "exception" else "in_transit",
            "trace_stage": stage, "trace_stage_at": at, "trace_latest_at": latest}


def _current_histories(db, caches, targets, user_id, can_manage):
    shared = {key: cache.result['history'] for key, cache in caches.items()
              if cache.result and isinstance(cache.result.get('history'), list)}
    keys = [key for key, cache in caches.items() if key not in shared and cache.action_id and cache.status == "not_confirmed"]
    if not keys:
        return shared
    if db.get_bind().dialect.name == "postgresql":
        
        
        sql = text("""SELECT c.key, proof->'history' AS history FROM ops_purchase_trace_cache c
            JOIN ops_purchase_actions a ON a.id=c.action_id AND a.kind='trace'
            CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(CAST(a.payload AS jsonb)->'tracks')='array'
                THEN CAST(a.payload AS jsonb)->'tracks' ELSE CAST('[]' AS jsonb) END)
                WITH ORDINALITY AS t(track,n)
            CROSS JOIN LATERAL (SELECT CAST(a.result AS jsonb)->CAST(t.n-1 AS text) AS proof) p
            WHERE c.key=ANY(:keys) AND c.status='not_confirmed' AND t.track->>'key'=c.key
              AND proof->>'status'=c.status AND (a.owner_id=:owner OR
                 (:manage AND t.track->'order_sns'=jsonb_build_array(CAST(:orders AS jsonb)->>c.key)
                  AND proof->>'source'='apispace'))""")
        args = {"keys": keys, "owner": user_id, "manage": can_manage,
                "orders": json.dumps({key: targets[key]["order_sn"] for key in keys})}
        return {**shared, **{row.key: row.history for row in db.execute(sql, args) if isinstance(row.history, list)}}
    histories = dict(shared)
    actions = db.query(PurchaseAction).filter(PurchaseAction.id.in_({caches[key].action_id for key in keys}),
                                              PurchaseAction.kind == "trace")
    if not can_manage:
        actions = actions.filter(PurchaseAction.owner_id == user_id)
    for action in actions:
        for i, track in enumerate(action.payload.get("tracks", [])):
            key = track.get("key")
            if key not in caches or caches[key].action_id != action.id:
                continue
            saved = action.result.get(str(i), {})
            matched = track.get("order_sns") == [targets[key]["order_sn"]] and saved.get("source") == "apispace"
            if saved.get("status") == caches[key].status and (action.owner_id == user_id or (can_manage and matched)):
                histories[key] = saved.get("history", [])
    return histories


def _warehouse_receipts(db, targets, now):
    
    
    orders = {target["tracking"]: target["order_sn"] for target in targets.values()}
    if db.get_bind().dialect.name == "postgresql":
        sql = text(f"""SELECT p.logistics_no,p.received_at,p.arrival_status FROM {WarehousePackage.__tablename__} p
            WHERE p.logistics_no=ANY(:numbers) AND p.match_status='matched' AND p.status='已签收'
              AND EXISTS (SELECT 1 FROM jsonb_array_elements(CASE
                  WHEN jsonb_typeof(CAST(p.matched_orders_json AS jsonb))='array' THEN CAST(p.matched_orders_json AS jsonb)
                  ELSE CAST('[]' AS jsonb) END) item
                  WHERE item->>'order_sn'=CAST(:orders AS jsonb)->>p.logistics_no)""")
        rows = db.execute(sql, {"numbers": list(orders), "orders": json.dumps(orders)})
    else:
        p = WarehousePackage
        found = db.query(p.logistics_no, p.received_at, p.arrival_status, p.matched_orders_json).filter(
            p.logistics_no.in_(orders), p.match_status == "matched", p.status == "已签收")
        rows = (r for r in found if any(isinstance(o, dict) and o.get("order_sn") == orders[r.logistics_no]
                                         for o in (r.matched_orders_json or [])))
    return {r.logistics_no: {"status": "warehouse_received", "received_at": r.received_at,
                             "arrival_status": r.arrival_status, "queried_at": now} for r in rows}


def enrich_traces(db, facts, user_id, now, *, refresh=False, max_queries=None, can_manage=False):
    """Only receives targets reconstructed from the caller's current authorized weekly cohort."""
    if refresh and not can_manage:
        raise HTTPException(403, "仅开品任务管理人员可刷新物流轨迹")
    now = _time(now)
    groups = defaultdict(list)
    targets = {}
    ambiguous = set()
    summary = {"eligible": 0, "limit": _REFRESH_LIMIT, "configured": False}
    try:
        token, limit, carriers = api.trace_config()
        summary["configured"] = bool(token and limit)
        for row in facts.values():
            target = row.pop("trace_target", None)
            if not target:
                continue
            carrier = api.trace_carrier(target["company"], carriers)
            if not carrier:
                row["trace_reason"] = "unavailable"
                continue
            key = api.trace_key(carrier, target["tracking"])
            if key in targets and targets[key]["order_sn"] != target["order_sn"]:
                ambiguous.add(key)
            groups[key].append(row)
            targets[key] = {**target, "carrier": carrier}
        for key in ambiguous:
            for row in groups.pop(key):
                row["trace_reason"] = "ambiguous_package"
            targets.pop(key)
        if not targets:
            return summary
        if len(targets) > _LIMIT:
            raise ValueError("本周待核运单过多")
        receipts = _warehouse_receipts(db, targets, now)
        for key, target in list(targets.items()):
            if target["tracking"] in receipts:
                projected = _project(receipts[target["tracking"]], target, now)
                for row in groups[key]:
                    row.update(projected)
                targets.pop(key)
        if not targets:
            db.rollback()
            return summary
        caches = {r.key: r for r in db.query(PurchaseTraceCache).filter(PurchaseTraceCache.key.in_(targets)).all()}
        history = _current_histories(db, caches, targets, user_id, can_manage)
        stock = cached_stock_traces(targets, now)
        needed = []
        for key, target in targets.items():
            cache = caches.get(key)
            result = None
            if cache:
                result = api.cached_result(cache)
                if key in history:
                    result["history"] = history[key]
            local = stock.get(key)
            if local and not cache:
                result = local
            if not api.reusable(cache, now) and not (local and not cache):
                needed.append(key)
            projected = (_project(result, target, now) if result else
                         {"trace_reason": "not_queried", "trace_carrier": target["carrier"],
                          "trace_company": target["company"],
                          "trace_warehouse": target["warehouse"], "trace_waybill_tail": target["tracking"][-4:]})
            for row in groups[key]:
                row.update(projected)
        summary["eligible"] = len(needed)
        db.rollback()  
        if not refresh or not needed:
            return summary
        if not summary["configured"]:
            summary["message"] = "物流查询凭证或每日限额未配置，本次未查询。"
            return summary
        allowed = _REFRESH_LIMIT if max_queries is None else min(_REFRESH_LIMIT, max(0, max_queries))
        deadline = monotonic() + 30
        for key in sorted(needed, key=lambda k: (targets[k]["ordered_at"], k))[:allowed]:
            if monotonic() >= deadline:
                break
            target = targets[key]
            orders = [target["order_sn"]]
            source = {"orders": [{"order_sn": orders[0], "logistics": [target]}]}
            preview = api.trace_preview(db, source, orders)
            if not preview["tracks"]:
                continue
            action = api.prepare(db, user_id, {"source_kind": "opening_artwork", "orders": orders}, "trace", preview)
            receipt = api.execute_trace(db, action, 0, preview)
            saved = receipt["result"].get("0", {})
            projected = _project(saved, target, now=api.now())
            if saved:
                summary["eligible"] -= 1
            for row in groups[key]:
                row.update(projected)
    except (SQLAlchemyError, HTTPException, ValueError) as exc:
        db.rollback()
        log.warning("opening express trace unavailable: %s", type(exc).__name__)
        summary.update(eligible=None, configured=False, message="本次物流核查未完整完成，请稍后核查已保存结果。")
        if isinstance(exc, HTTPException) and exc.status_code == 429:
            summary["message"] = "今日物流查询额度已用完，已查询结果保留。"
        for row in facts.values():
            if row.pop("trace_target", None):
                row["trace_reason"] = "unavailable"
        for linked in groups.values():
            for row in linked:
                if row.get("trace_reason") in (None, "not_queried"):
                    row["trace_reason"] = "unavailable"
    return summary
