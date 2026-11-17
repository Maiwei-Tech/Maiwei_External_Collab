"""Frozen native catalogue batches over the existing durable purchase claim."""
from fastapi import HTTPException

from . import catalog_purchase_check as checks
from . import catalog_purchase_source as source
from . import purchase_actions as service
from .catalog_purchase_schemas import CatalogCheck, CatalogCheckTarget, CatalogPlanItem, CatalogPreview
from .purchase_action_models import PurchaseAction
from .catalog_purchase_purchaser import read_purchasers, read_purchaser_snapshot


def checked(api, body, user, db, exclude_id=None):
    targets = [CatalogCheckTarget(**item.model_dump(exclude={"quantity","wid","expect_date","remark","check_fingerprint","allow_existing","exclude_action_id"}),
        exclude_action_id=exclude_id or item.exclude_action_id) for item in body.items]
    result = checks.check(api, CatalogCheck(targets=targets), user, db, internal=exclude_id is not None)
    for item, row in zip(body.items, result["rows"]):
        if row["status"] == "unknown" or row["fingerprint"] != item.check_fingerprint:
            raise HTTPException(409, "采购信息已变化或待核，请重新核对。本次尚未创建计划。")
        if row["status"] == "existing" and not item.allow_existing:
            raise HTTPException(409, "已有采购流程，请明确确认追加后重新核对")
    return result["rows"]


def preview(api, body, user, db):
    rows = checked(api, body, user, db)
    db.commit()  
    purchasers = read_purchaser_snapshot(api.post_lingxing, body.items)
    warehouses = api.warehouses()
    request = {"remark": service.portal_plan_remark(body.remark, user), "data": []}
    targets = []
    for item, row in zip(body.items, rows):
        if item.expect_date and item.expect_date < service.now().date(): raise HTTPException(422, "期望到货日期不能早于今天")
        if not any(warehouse["wid"] == item.wid for warehouse in warehouses): raise HTTPException(422, "所选仓库不是当前有效本地仓")
        data = service.create_plan_body({"local_sku": item.local_sku, "sid": item.plan_sid}, item.quantity, item.wid, item.expect_date, "")["data"][0]
        if not item.plan_sid:
            data.pop("sid")
        data["remark"] = item.remark.strip()
        if purchasers[item.local_sku]['uid'] is not None:
            data['cg_uid'] = purchasers[item.local_sku]['uid']
        request["data"].append(data)
        targets.append({**row["identity"], "plan_sid": item.plan_sid})
    frozen = body.model_dump(mode="json")["items"]
    payload = {"catalog_batch": True, "plan_batch": True, "catalog_items": frozen, "items": frozen, "targets": targets, "request": request,
        "purchasers": purchasers}
    identity = {"source_kind": "catalog", "targets": targets}
    service.guard(db)
    
    if service.unresolved_plan(db, user.id, identity, payload) is not None:
        raise HTTPException(409, "同商品存在结果未决的采购操作，请恢复原回执")
    wanted = {item.local_sku for item in body.items}
    drafts = db.query(PurchaseAction).filter_by(owner_id=user.id, kind="plan", status="prepared").all()
    for action in drafts:
        if action.payload.get("catalog_batch") is True and any(item.get("local_sku") in wanted for item in action.payload.get("catalog_items", [])):
            action.status, action.updated_at = "superseded", service.now()
    result = service.prepare(db, user.id, identity, "plan", payload)
    
    if result.status == "superseded":
        result.status, result.updated_at = "prepared", service.now()
        db.commit()
    return service.serialize(result)


def authorize(api, action, user, db, *, write=False):
    if action.kind != "plan" or action.payload.get("catalog_batch") is not True or action.payload.get("plan_batch") is not True or action.identity.get("source_kind") != "catalog":
        raise HTTPException(403, "请使用原采购操作入口")
    try:
        items = [CatalogPlanItem(**item) for item in action.payload["catalog_items"]]
        data = action.payload["request"]["data"]
        targets = action.payload["targets"]
        if not items or len(items) > 100 or len(items) != len(data) or len(targets) != len(items) or action.identity.get("targets") != targets: raise ValueError()
        for item, frozen, target in zip(items, data, targets):
            if target != {"source_kind":"catalog", "product_id":item.product_id,"local_sku":item.local_sku,"plan_sid":item.plan_sid}: raise ValueError()
            if (frozen.get("sku"), str(frozen.get("sid") or ""), frozen.get("wid"), frozen.get("quantity_plan")) != (item.local_sku, item.plan_sid, item.wid, item.quantity): raise ValueError()
    except (KeyError, ValueError, TypeError):
        raise HTTPException(409, "原目录采购批次身份或数量异常，请核实原操作")
    with api._get_engine().connect() as conn:
        allowed = api._resolve_user_sid_filter(user, db, conn, None)
        owners = set()
        catalogs = source.resolve_batch(conn, db, user, items, write=write)
        for item, catalog in zip(items, catalogs):
            if item.plan_sid:
                source.destination(conn, allowed, item.plan_sid, catalog["operator"])
            owners.add(catalog["operator"])
        if len(owners) != 1: raise HTTPException(409, "本批商品当前归属已变化，请重新核对")
    return CatalogPreview(items=items)


def execute(api, action, user, db):
    body = authorize(api, action, user, db, write=action.status == "prepared")
    service.guard(db)
    db.refresh(action)
    if action.status != "prepared":
        db.commit()
        return service.serialize(action)
    unresolved = service.unresolved_plan(db, user.id, action.identity, action.payload, exclude_id=action.id)
    if unresolved is not None: raise HTTPException(409, "同商品有结果未决采购操作，请先核实")
    frozen_data = action.payload['request']['data']
    action.status, action.updated_at = "checking", service.now()
    db.commit()
    try:
        purchasers = read_purchasers(api.post_lingxing, body.items)
        for item, frozen in zip(body.items, frozen_data):
            if frozen.get('cg_uid') != purchasers[item.local_sku]:
                raise HTTPException(409, f'SKU {item.local_sku} 的采购员已变化或原计划未带采购员，请重新核对后提交')
        checked(api, body, user, db, action.id)
        return service.execute_plan(db, action, api.post_lingxing, claimed=True)
    except Exception as error:
        db.rollback()
        service.guard(db)
        db.refresh(action)
        if action.status == "checking":
            action.status, action.updated_at = "failed", service.now()
            note = error.detail if isinstance(error, HTTPException) and isinstance(error.detail, str) else "提交前核查未完成"
            action.result = {**action.result, "failure_reason": "precheck_rejected", "retry_allowed": True,
                "note": note + "；本次未向领星发起创建，原记录已保留，可重新核对后提交。"}
            db.commit()
        raise
