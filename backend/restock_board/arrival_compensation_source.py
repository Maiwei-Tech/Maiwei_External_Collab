"""Bounded, read-only purchase/trace and Portal exception mirror adapters."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import logging

from sqlalchemy import bindparam, text

import database
from config import config
from .purchase_action_models import PurchaseAction, PurchaseTraceCache
from .purchase_action_source import public_purchase_allowed
from .purchase_actions import trace_carrier, trace_key, trace_config
from logistics_query.service import confirmed

log = logging.getLogger(__name__)
SOURCES = {1: ("2026新品异常", "demoexternalidentifier0002", "0losYN"),
           2: ("亚马逊异常", "demoexternalidentifier0001", "0waXYC")}
MAX_RECORDS = 1000


def utc(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    
    return value.replace(tzinfo=timezone(timedelta(hours=8))).astimezone(timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def integer(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return int(number) if number.is_finite() and number >= 0 and number == number.to_integral_value() else None
    except (ValueError, InvalidOperation):
        return None


def refs(value):
    if isinstance(value, str):
        value = value.strip()
        if value.startswith("PP"):
            return {value}
        try:
            return refs(json.loads(value))
        except (ValueError, TypeError):
            return set()
    if isinstance(value, list):
        return set().union(*(refs(one) for one in value)) if value else set()
    if isinstance(value, dict):
        return {str(value["plan_sn"]).strip()} if value.get("plan_sn") else set()
    return set()


def complete_sync_summary(value, *, plan=False):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return False
    if not isinstance(value, dict) or value.get("ok") is not True:
        return False
    if plan:
        return type(value.get("skipped_missing_plan_sn")) is int and value["skipped_missing_plan_sn"] == 0
    skipped = value.get("skipped")
    return isinstance(skipped, dict) and all(type(skipped.get(key)) is int and skipped[key] == 0
        for key in ("orders_missing_order_sn", "items_missing_id", "logistics_missing_pol_id"))


def load_purchase_scope(conn, db, user, offer, now):
    """Authorize physical lines before any Portal exception lookup; no inventory read."""
    sku, sid = offer["local_sku"], str(offer["sid"])
    public = public_purchase_allowed(conn, db, user, sku)
    params = {"sku": sku, "sid": sid, "public": int(public)}
    plans = conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(3000) */ plan_sn,sku,is_combo
        FROM erp_purchase_plans WHERE sku=:sku AND status IN (-2,2,121)
          AND (sid=:sid OR (:public=1 AND COALESCE(sid,0)=0))
        ORDER BY create_time DESC LIMIT 51"""), params).mappings().all()
    if len(plans) > 50:
        raise ValueError("PurchaseScopeLimit")
    plan_sns = {row["plan_sn"] for row in plans if row["sku"] == sku}
    is_combo = any(integer(row["is_combo"]) == 1 for row in plans if row["sku"] == sku)
    clauses = []
    for index, plan in enumerate(sorted(plan_sns)):
        params[f"p{index}"] = plan
        clauses.append(f"(i.plan_sn=:p{index} OR JSON_CONTAINS(i.relation_purchase_plan_json,JSON_QUOTE(:p{index})) OR JSON_CONTAINS(i.relation_purchase_plan_json,JSON_OBJECT('plan_sn',:p{index})))")
    related = " OR ".join(clauses) or "0=1"
    rows = conn.execute(text(f"""SELECT /*+ MAX_EXECUTION_TIME(3000) */ i.order_sn,i.item_id,i.sku,i.sid,
        i.plan_sn,i.relation_purchase_plan_json,i.quantity_real,i.quantity_receive,
        i.quantity_entry,i.quantity_return,o.synced_at
        FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
        WHERE i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0
          AND o.status IN (1,2,3,9,121) AND COALESCE(o.sub_status,0)<>7
          AND (i.sid=:sid OR (:public=1 AND COALESCE(i.sid,'0') IN ('','0')))
          AND (i.sku=:sku OR {related}) AND i.quantity_entry=0
          AND i.quantity_real>i.quantity_return
        ORDER BY o.create_time DESC,i.order_sn,i.item_id LIMIT 1001"""), params).mappings().all()
    if len(rows) > MAX_RECORDS:
        raise ValueError("PurchaseScopeLimit")
    scoped = []
    for row in rows:
        linked = ({str(row["plan_sn"] or "").strip()} | refs(row["relation_purchase_plan_json"])) & plan_sns
        if (str(row["sid"] or "0") == sid or (public and str(row["sid"] or "0") in ("0", ""))) and (row["sku"] == sku or linked):
            if not isinstance(row["sku"], str) or not row["sku"].strip() or len(row["sku"]) > 255 or not str(row["order_sn"] or "").strip():
                raise ValueError("InvalidPurchaseIdentity")
            scoped.append(dict(row))
    orders = sorted({row["order_sn"] for row in scoped})
    logs = []
    if orders:
        query = text("""SELECT /*+ MAX_EXECUTION_TIME(3000) */ order_sn,logistics_company,logistics_order_no
            FROM erp_purchase_order_logistics WHERE order_sn IN :orders AND is_deleted=0
            ORDER BY order_sn,pol_id LIMIT 5001""").bindparams(bindparam("orders", expanding=True))
        logs = [dict(row) for row in conn.execute(query, {"orders": orders}).mappings()]
        if len(logs) > 5000:
            raise ValueError("PurchaseLogisticsLimit")
    watermarks = conn.execute(text("""SELECT last_success_end_time,last_run_summary FROM erp_purchase_order_sync_state
        WHERE sync_key='purchase_orders_incremental' LIMIT 2""")).all()
    at = utc(watermarks[0][0]) if len(watermarks) == 1 else None
    fresh = at is not None and now-timedelta(minutes=90) <= at <= now+timedelta(minutes=1) and complete_sync_summary(watermarks[0][1])
    if any(row["sku"] != sku for row in scoped):
        plans_at = conn.execute(text("""SELECT last_success_end_time,last_run_summary FROM erp_purchase_plan_sync_state
            WHERE sync_key='purchase_plans_incremental' LIMIT 2""")).all()
        stamp = utc(plans_at[0][0]) if len(plans_at) == 1 else None
        plan_fresh = stamp is not None and now-timedelta(minutes=90) <= stamp <= now+timedelta(minutes=1) and complete_sync_summary(plans_at[0][1], plan=True)
        for row in scoped:
            row["plan_fresh"] = row["sku"] == sku or plan_fresh
    return {"sku": sku, "combo": is_combo, "rows": scoped, "logistics": logs, "fresh": fresh,
            "synced_at": at.isoformat() if at else None}


def load_trace_facts(db, user_id, logs):
    """Only shared safe cache fields and this user's executed observations are read."""
    if not any(str(row.get("logistics_order_no") or "").strip() for row in logs):
        return {}, {}
    _, _, carriers = trace_config()
    keys = {}
    for row in logs:
        company = str(row.get("logistics_company") or "").strip()
        number = str(row.get("logistics_order_no") or "").strip().upper()
        if number:
            pair = (row["order_sn"], number)
            key = trace_key(trace_carrier(company, carriers) or company, number)
            keys[pair] = None if pair in keys and keys[pair] != key else key
    facts = {}
    wanted = set(keys.values()) - {None}
    if wanted:
        for row in db.query(PurchaseTraceCache).filter(PurchaseTraceCache.key.in_(wanted)).limit(5001).all():
            status = 'unknown' if row.status == 'signed' and not confirmed(row.result) else row.status
            observed = (row.last_error or {}).get('queried_at') if row.status == 'unavailable' else row.queried_at
            facts[row.key] = {'status': status, 'at': utc(observed or row.queried_at)}
        current_keys = set(facts)
        actions = db.query(PurchaseAction).filter_by(owner_id=user_id, kind="trace").order_by(PurchaseAction.updated_at.desc()).limit(201).all()
        for action in actions[:200]:
            for index, track in enumerate((action.payload or {}).get("tracks", [])):
                if not isinstance(track, dict) or track.get("key") not in wanted:
                    continue
                if track['key'] in current_keys:
                    continue  
                result = (action.result or {}).get(str(index))
                if not isinstance(result, dict) or not result.get("status") or result["status"] in {"skipped", "pending", "running"}:
                    continue
                at = utc(result.get("queried_at"))
                state = 'unknown' if result['status'] == 'signed' and not confirmed(result) else result['status']
                previous = facts.get(track["key"])
                if at is None:
                    
                    if state != 'signed':
                        facts[track["key"]] = {"status": "unknown", "at": None}
                elif previous is None or previous["at"] is not None and at >= previous["at"]:
                    facts[track["key"]] = {'status': state, 'at': at}
        if len(actions) > 200:
            
            
            cutoff = utc(actions[199].updated_at)
            for key in wanted - current_keys:
                found = facts.get(key) or {}
                if cutoff is None or found.get("at") is None or found["at"] <= cutoff:
                    facts[key] = {"status": "unknown", "at": None}
    return keys, facts


def purchase_evidence(scope, keys, facts, now):
    groups, packages = defaultdict(list), defaultdict(set)
    for row in scope["rows"]:
        groups[(row["sku"], row["order_sn"])].append(row)
    invalid_orders = set()
    for row in scope["logistics"]:
        number = str(row.get("logistics_order_no") or "").strip().upper()
        if not number:
            invalid_orders.add(row["order_sn"])
        else:
            packages[row["order_sn"]].add(number)
    signed, pending = defaultdict(set), not scope["fresh"]
    for (sku, order), rows in groups.items():
        amounts = [integer(row["quantity_receive"]) for row in rows]
        stamps = [utc(row["synced_at"]) for row in rows]
        valid = scope["fresh"] and all(row.get("plan_fresh", True) for row in rows) and all(value is not None and value > 0 for value in amounts)
        
        
        valid = valid and all(at is not None and at <= now+timedelta(minutes=1) for at in stamps)
        numbers = packages[order]
        valid = valid and bool(numbers) and order not in invalid_orders
        for number in numbers:
            found = facts.get(keys.get((order, number))) or {}
            valid = valid and found.get("status") == "signed" and found.get("at") is not None and found["at"] <= now+timedelta(minutes=1)
        if valid:
            signed[sku].add(order)
        else:
            pending = True
    return dict(signed), {"status": "pending" if pending else "complete",
        "signedPurchaseOrders": sorted(set().union(*signed.values()) if signed else set()),
        "syncedAt": scope["synced_at"],
        "note": "按当前采购镜像全部有效运单与既有签收缓存核对，未重新查询物流；仅完整签收PO参与关联" if not pending else "采购镜像或全部包裹签收证据待核；未重新查询物流，待核PO不参与异常匹配"}


def source_status(state, now):
    if not state or state.get("last_success_at") is None and state.get("status") == "new":
        return {"status": "never", "synced_at": None, "revision": 0}
    at = utc(state.get("last_success_at"))
    if at is None or at > now+timedelta(minutes=1):
        return {"status": "unavailable", "synced_at": None, "revision": state.get("revision") or 0}
    minutes = ((config.get("stock_check") or {}).get("exception_sheet") or {}).get("stale_minutes", 15)
    if type(minutes) is not int or minutes <= 0:
        minutes = 15
    return {"status": "ready" if state.get("status") == "ready" and now-at <= timedelta(minutes=minutes) else "stale",
            "synced_at": at.isoformat(), "revision": state.get("revision") or 0}


def read_mirror(skus, parent, orders, combo, now, *, engine=None):
    """Read one consistent PG snapshot; failures are isolated by source savepoints."""
    engine = engine or database.engine
    if engine is None:
        raise RuntimeError("ExceptionMirrorUnavailable")
    states, records = [], []
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        with conn.begin():
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout = '3000ms'"))
            columns = set(conn.execute(text("""SELECT column_name FROM information_schema.columns
                WHERE table_schema='public' AND table_name='stock_check_exception_records'""")).scalars())
            if not columns:
                raise RuntimeError("ExceptionMirrorUnavailable")
            multi = "source_id" in columns
            raw_states = {row["id"]: dict(row) for row in conn.execute(text("""SELECT id,source_token,sheet_id,status,revision,last_success_at
                FROM public.stock_check_exception_sync_state WHERE id IN (1,2)""")).mappings()}
            for source_id, (name, token, sheet) in SOURCES.items():
                raw = raw_states.get(source_id) if multi or source_id == 1 else None
                state = source_status(raw, now)
                if raw and (raw["source_token"] != token or raw["sheet_id"] != sheet):
                    state["status"], state["synced_at"] = "unavailable", None
                state.update(source_id=source_id, source_name=name)
                if state["synced_at"]:
                    try:
                        with conn.begin_nested():
                            select_source = "source_id" if multi else "1 AS source_id"
                            query = text(f"""SELECT {select_source},source_row,sku,combo_sku,purchase_order,
                                bad_quantity,quantity_status,quantity_scope,merged_bad_quantity,quantity_range,
                                detail,handling_result,handling_date,replenishment,source_url,source_snapshot_time
                                FROM public.stock_check_exception_records
                                WHERE {('source_id=:source AND ' if multi else '')}
                                  (sku IN :skus {('OR combo_sku=:parent' if combo else '')})
                                  AND (purchase_order IN :orders OR purchase_order='')
                                ORDER BY source_row LIMIT 1001""").bindparams(bindparam("skus", expanding=True), bindparam("orders", expanding=True))
                            found = [dict(row) for row in conn.execute(query, {"source": source_id, "skus": sorted(skus), "parent": parent, "orders": sorted(orders)}).mappings()]
                            if len(found) > MAX_RECORDS or any(utc(row.pop("source_snapshot_time")) != utc(state["synced_at"]) for row in found):
                                raise ValueError("ExceptionMirrorIncomplete")
                            records.extend(found)
                    except Exception as error:
                        log.warning("event=arrival_exception.source_unavailable source_id=%d error_type=%s", source_id, type(error).__name__)
                        state["status"], state["synced_at"] = "unavailable", None
                states.append(state)
    return states, records
