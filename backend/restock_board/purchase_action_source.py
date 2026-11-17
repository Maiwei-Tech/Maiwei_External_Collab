"""Authorized purchase evidence for one exact offer, including public PP children."""
from sqlalchemy import or_, select, text
from fastapi import HTTPException
from auth.models import User, UserAlias
from auth.utils import is_admin
from auth.developer_grant import product_developer_scope_names
from .purchase_evidence import plan_refs, qty


def public_purchase_allowed(conn, db, user, sku):
    rows = conn.execute(text("""
        SELECT product_developer FROM productList WHERE sku = :sku LIMIT 2
    """), {"sku": sku}).mappings().all()
    if len(rows) != 1 or not str(rows[0].get("product_developer") or "").strip():
        return False
    name = str(rows[0]["product_developer"]).strip()
    if is_admin(user):
        return True
    owners = db.query(User.id, User.full_name).filter(User.is_active.is_(True), or_(
        User.full_name == name,
        User.id.in_(select(UserAlias.user_id).where(UserAlias.alias == name))
    )).all()
    
    if len(owners) != 1:
        return False
    return owners[0].id == user.id or owners[0].full_name in product_developer_scope_names(user, db)


def load_source(conn, db, user, offer, *, pending_only=False):
    sku, sid = str(offer.get("local_sku") or "").strip(), str(offer["sid"])
    if not sku:
        raise HTTPException(409, "本地 SKU 缺失，请先核实商品映射")
    public = public_purchase_allowed(conn, db, user, sku)
    plans = conn.execute(text("""
        SELECT plan_sn, sku, wid, warehouse_name, quantity_plan, status_text,
               create_time
        FROM erp_purchase_plans
        WHERE sku = :sku AND status <> -3
          AND (sid = :sid OR (:public = 1 AND COALESCE(sid, 0) = 0))
        ORDER BY create_time DESC, plan_sn DESC LIMIT 51
    """), {"sku": sku, "sid": sid, "public": int(public)}).mappings().all()
    truncated = len(plans) > 50
    if pending_only and truncated:
        raise HTTPException(422, "所选商品采购计划超过50条，请缩小范围或使用单品核查；本次未准备物流查询")
    plans = plans[:50]
    refs = {p["plan_sn"] for p in plans}
    params = {"sku": sku, "sid": sid, "public": int(public)}
    for index, ref in enumerate(sorted(refs)):
        params[f"p{index}"] = ref
    binds = ",".join(":" + key for key in params if key.startswith("p") and key != "public")
    linked = " OR ".join(
        f"JSON_CONTAINS(i.relation_purchase_plan_json, JSON_OBJECT('plan_sn', :p{n}))"
        for n in range(len(refs)))
    
    plan_filter = f"(i.plan_sn IN ({binds}) OR {linked})" if refs else "0 = 1"
    pending_scope = """AND COALESCE(i.source_is_delete, 0) = 0
          AND o.status <> -1 AND COALESCE(o.sub_status, 0) <> 7
          AND i.quantity_entry = 0 AND i.quantity_real > i.quantity_return
          AND NOT EXISTS (SELECT 1 FROM erp_purchase_plans canceled
              WHERE canceled.status = -3 AND (canceled.plan_sn = i.plan_sn
                 OR JSON_CONTAINS(i.relation_purchase_plan_json, JSON_OBJECT('plan_sn', canceled.plan_sn))))""" if pending_only else ""
    row_limit = 5001 if pending_only else 201
    rows = conn.execute(text(f"""
        SELECT i.order_sn, i.item_id, i.plan_sn, i.relation_purchase_plan_json,
               i.sku, i.product_name, i.wid, i.ware_house_name, i.quantity_real,
               i.quantity_receive, i.quantity_entry, i.quantity_return, i.quantity_exchange,
               o.status_text, o.status_shipped_text, o.order_time, o.synced_at
        FROM erp_purchase_order_items i
        JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
        WHERE i.is_deleted = 0
          AND (i.sid = :sid OR (:public = 1 AND COALESCE(i.sid, 0) = 0))
          AND (i.sku = :sku OR {plan_filter})
          {pending_scope}
        ORDER BY o.create_time DESC, i.order_sn, i.item_id LIMIT {row_limit}
    """), params).mappings().all()
    if pending_only and len(rows) > 5000:
        raise HTTPException(422, "所选商品待核采购明细超过5000条，请缩小范围；本次未准备物流查询")
    truncated = truncated or (not pending_only and len(rows) > 200)
    orders = {}
    for r in rows if pending_only else rows[:200]:
        order = orders.setdefault(r["order_sn"], {
            "order_sn": r["order_sn"], "purchase_status": r["status_text"],
            "arrival_status": r["status_shipped_text"],
            "order_time": str(r["order_time"] or "").strip() or None,
            "updated_at": str(r["synced_at"] or ""), "items": [], "logistics": []})
        order["items"].append({
            "item_id": r["item_id"],
            "product_name": str(r["product_name"] or "").strip() or None,
            "sku": r["sku"], "wid": r["wid"], "warehouse": r["ware_house_name"],
            "plan_sns": sorted(({r["plan_sn"]} | plan_refs(r["relation_purchase_plan_json"])) & refs),
            "purchased": qty(r["quantity_real"]), "pending": qty(r["quantity_receive"]),
            "entered": qty(r["quantity_entry"]),
            "returned": qty(r.get("quantity_return")), "exchanged": qty(r.get("quantity_exchange"))})
    if orders:
        params = {f"o{n}": key for n, key in enumerate(orders)}
        binds = ",".join(":" + key for key in params)
        logs = conn.execute(text(f"""
            SELECT order_sn, pol_id, logistics_company, logistics_order_no
            FROM erp_purchase_order_logistics
            WHERE is_deleted = 0 AND order_sn IN ({binds})
            ORDER BY order_sn, pol_id
        """), params).mappings().all()
        for r in logs:
            orders[r["order_sn"]]["logistics"].append({
                "company": r["logistics_company"] or "",
                "tracking": str(r["logistics_order_no"] or "").strip(),
                "id": str(r["pol_id"])})
    return {"sku": sku, "public_allowed": public, "truncated": truncated,
            "orders": list(orders.values()),
            "plans": [{"plan_sn": p["plan_sn"], "quantity": p["quantity_plan"],
                       "status": p["status_text"]} for p in plans],
            "note": "店铺采购按SID隔离；公共采购按商品开发人授权。物流为采购单级证据，未分配SKU数量。"}


def attach_latest_trace(db, user, source, *, canonical=False):
    """Display the user's saved receipt on already-authorized tracks; never query upstream."""
    from .purchase_action_models import PurchaseAction
    if canonical:
        from .purchase_actions import trace_carrier, trace_key, trace_config
        _, _, carriers = trace_config()
        log_key = lambda log: trace_key(trace_carrier(log.get('company'), carriers)
            or log.get('company'), log.get('tracking'))
    else:
        log_key = lambda log: log['tracking']
    wanted = {(o['order_sn'], log_key(log)): log
              for o in source['orders'] for log in o['logistics']}
    if not wanted:
        return source
    actions = db.query(PurchaseAction).filter_by(owner_id=user.id, kind='trace').order_by(
        PurchaseAction.created_at.desc()).limit(200).all()
    seen = set()
    for action in actions:
        for index, track in enumerate(action.payload.get('tracks', [])):
            result = action.result.get(str(index))
            if not result or result.get('status') == 'skipped':
                continue
            for order_sn in track.get('order_sns', []):
                key = (order_sn, track.get('key') if canonical else track.get('tracking'))
                if key in wanted and key not in seen:
                    wanted[key]['trace'] = {k: result.get(k) for k in (
                        'status', 'signed_at', 'sign_verified', 'signed_detail', 'history', 'queried_at', 'error_message', 'source')}
                    seen.add(key)
    return source
