"""Durable plan history and bounded, user-triggered ERP reconciliation. No ERP writes on reads."""
from collections import Counter
from datetime import timedelta
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.models import User
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_any_menu
from . import purchase_actions as service
from . import purchase_plan_check as live
from .purchase_action_models import PurchaseAction

router = APIRouter(prefix="/records/plans", tags=["采购提交记录"])
permission = require_any_menu("amz_restock_workbench", "amz")
TIMEOUT_SECONDS = 120


def api():
    from . import purchase_action_router
    return purchase_action_router


def authorize(action, user, db, *, write=False):
    if action.kind != "plan" or action.payload.get("restockTaskId"):
        raise HTTPException(403, "请使用原采购操作入口")
    if action.payload.get("catalog_batch"):
        from . import catalog_purchase_service
        return catalog_purchase_service.authorize(api(), action, user, db, write=write)
    if action.payload.get("plan_batch"):
        from . import purchase_plan_batch
        return purchase_plan_batch.authorize(api(), action, user, db, write)
    with api()._get_engine().connect() as conn:
        offer = api().resolve_plan(conn, db, user, api().Identity(**action.identity))
        if api().identity_of(offer) != action.identity:
            raise HTTPException(409, "商品映射已变化，请核实原操作")
        api().check_plan_destination(conn, db, user, action, offer, verify_link=write)


def record(action):
    rows = action.payload.get("request", {}).get("data", [])
    return {**service.serialize(action), "updated_at": action.updated_at.isoformat(sep=" "),
        "sku_count": len({row.get("sku") for row in rows}), "quantity": sum(row.get("quantity_plan", 0) for row in rows),
        "source": "catalog" if action.payload.get("catalog_batch") else "offer",
        "rows": [{"sku": row.get("sku"), "sid": str(row.get("sid") or ""), "wid": row.get("wid"),
                  "quantity": row.get("quantity_plan"), "remark": row.get("remark", ""),
                  "expect_date": row.get("expect_arrive_time"),
                  "purchaser": purchaser_label(action.payload, row)} for row in rows],
        "can_retry": action.status == "failed" and action.result.get("retry_allowed") is True and bool(action.payload.get("plan_batch"))
                     and not action.payload.get("restockTaskId") and not action.result.get("retry_action_id"),
        "can_reconcile": not action.payload.get("restockTaskId") and action.status in ("prepared", "checking", "running", "unknown")}


def purchaser_label(payload, row):
    if not payload.get('catalog_batch'):
        return ''
    uid = row.get('cg_uid')
    snapshot = payload.get('purchasers', {}).get(row.get('sku'))
    if snapshot is not None and snapshot.get('uid') == uid:
        if uid is None:
            return '未指定'
        return snapshot.get('name') or f'采购员ID：{uid}（姓名未记录）'
    return f'采购员ID：{uid}（姓名未记录）' if uid else '历史未记录'


def destination_names(items):
    """Resolve the current page's destination labels from local mirrors, never ERP."""
    sids = {row['sid'] for item in items for row in item['rows'] if row['sid']}
    wids = {str(row['wid']) for item in items for row in item['rows'] if row['wid']}
    shops, warehouses = {}, {}
    if not sids and not wids:
        return shops, warehouses
    with api()._get_engine().connect() as conn:
        if sids:
            query = text('SELECT sid, Shop_Name AS name FROM amz_shop_list WHERE sid IN :ids').bindparams(bindparam('ids', expanding=True))
            shops = {str(row['sid']): row['name'] for row in conn.execute(query, {'ids': sorted(sids)}).mappings()}
        if wids:
            query = text('''SELECT wid, cangku_name AS name, COUNT(*) AS n FROM cangku
                WHERE wid IN :ids AND cangku_name IS NOT NULL AND cangku_name <> ''
                GROUP BY wid, cangku_name ORDER BY n DESC, cangku_name''').bindparams(bindparam('ids', expanding=True))
            for row in conn.execute(query, {'ids': sorted(wids)}).mappings():
                warehouses.setdefault(str(row['wid']), row['name'])
    return shops, warehouses


@router.get("")
def history(page: int = Query(default=1, ge=1, le=10000), page_size: int = Query(default=20, ge=1, le=50),
            user: User = Depends(permission), db: Session = Depends(get_db)):
    all_records = is_admin(user)
    query = db.query(PurchaseAction).filter(PurchaseAction.kind == "plan",
        PurchaseAction.status != "superseded")
    if not all_records:
        query = query.filter(PurchaseAction.owner_id == user.id)
    total = query.count()
    values = query.order_by(PurchaseAction.created_at.desc(), PurchaseAction.id.desc()).offset((page-1)*page_size).limit(page_size).all()
    owners = {owner.id: owner.full_name or owner.username for owner in db.query(User.id, User.full_name, User.username)
              .filter(User.id.in_({action.owner_id for action in values})).all()} if values else {}
    items = []
    for action in values:
        item = {**record(action), "owner_id": action.owner_id,
                "owner_name": owners.get(action.owner_id) or f"账号 #{action.owner_id}"}
        if action.owner_id != user.id:
            item["can_retry"] = item["can_reconcile"] = False
        items.append(item)
    try:
        shops, warehouses = destination_names(items)
    except SQLAlchemyError:
        shops, warehouses = {}, {}
    for item in items:
        for row in item['rows']:
            row['shop_name'] = shops.get(row['sid']) or ('店铺名称未读取' if row['sid'] else '公共采购（未选店铺）')
            row['warehouse_name'] = warehouses.get(str(row['wid'])) or ('仓库名称未读取' if row['wid'] else '未指定仓库')
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "scope": "all" if all_records else "mine"}


def relevant(rows, wanted):
    
    return [row for row in rows if str(row.get("sku") or "").casefold() in wanted]


def evidence(action):
    at = service.now()
    started = live.stamp(action.result.get("submitted_at")) or action.created_at
    if at - started > timedelta(days=30):
        raise HTTPException(409, "原提交超过30天，请人工核实原单，不能自动重提")
    body = {"start_date": started.strftime("%Y-%m-%d"), "end_date": at.strftime("%Y-%m-%d")}
    deadline = time.monotonic() + 55
    plans = live.live_pages(api().post_lingxing, live.PLAN_PATH, {**body, "search_field_time": "creator_time"}, deadline)
    orders = live.live_pages(api().post_lingxing, live.ORDER_PATH, {**body, "search_field_time": "create_time"}, deadline)
    request = action.payload["request"]["data"]
    wanted = {row["sku"].casefold() for row in request}
    if any(not isinstance(row.get("sku"), str) or not row["sku"].strip() for row in plans):
        raise HTTPException(503, "采购计划商品身份未读齐，暂不能确认创建失败")
    plans = relevant(plans, wanted)
    for order in orders:
        if not isinstance(order.get("item_list"), list) or any(not isinstance(row, dict)
                or not isinstance(row.get("sku"), str) or not row["sku"].strip() for row in order["item_list"]):
            raise HTTPException(503, "采购单明细未读齐，暂不能确认创建失败")
    order_items = relevant([row for order in orders for row in order["item_list"]], wanted)
    if not plans and not order_items:
        return "failed", {"note": "提交超时，实时核查未发现原SKU的采购计划或采购单，可按原记录重新提交。",
            "failure_reason": "timeout_no_erp_record", "retry_allowed": True}
    
    expected = Counter((row["sku"], str(row.get("sid") or "0"), row.get("wid"), row["quantity_plan"], row.get("remark", "")) for row in request)
    actual = Counter((row.get("sku"), str(row.get("sid") or "0"), live.integer(row.get("wid")),
                      live.integer(row.get("quantity_plan")), row.get("remark", "")) for row in plans)
    groups = {row.get("ppg_sn") for row in plans}
    times = [live.stamp(row.get("create_time")) for row in plans]
    products = {item["local_sku"]: item["product_id"] for item in action.payload.get("catalog_items", [])}
    if (plans and expected == actual and len(groups) == 1 and next(iter(groups))
            and all(row.get("plan_remark") == action.payload["request"].get("remark", "") for row in plans)
            and all(value is not None and started-timedelta(seconds=5) <= value <= at+timedelta(minutes=1) for value in times)
            and all(row.get("status") in (2, 121) for row in plans)
            and all(not products or live.integer(row.get("product_id")) == products.get(row.get("sku")) for row in plans)
            and all(isinstance(row.get("plan_sn"), str) and row["plan_sn"].startswith("PP") for row in plans)):
        return "success", {"plan_sns": [row["plan_sn"] for row in plans], "ppg_sn": next(iter(groups)),
            "note": "已实时核实原采购计划，成功回执已恢复，无需重复提交。", "recovered": True}
    return "unknown", {"note": "发现原SKU的采购记录，但批次或明细未完全匹配，请核实原单，未开放重复提交。"}


def reconcile(action, user, db):
    authorize(action, user, db)
    service.guard(db)
    db.refresh(action)
    if action.status not in ("prepared", "checking", "running", "unknown"):
        db.commit()
        return service.serialize(action)
    at = service.now()
    started = live.stamp(action.result.get("submitted_at")) or action.updated_at
    if action.result.get("provider_code") == "3001008" and action.result.get("rejected_before_create") is True and action.status == "prepared":
        action.status = "failed"
        action.result = {**action.result, "retry_allowed": True}
        action.updated_at = at
        db.commit()
        return service.serialize(action)
    if action.status == "prepared":
        
        db.commit()
        return service.serialize(action)
    checking = live.stamp(action.result.get("reconcile_started_at"))
    last_check = live.stamp(action.result.get("reconciled_at"))
    if at-started < timedelta(seconds=TIMEOUT_SECONDS) or (checking and at-checking < timedelta(seconds=90)) or (last_check and at-last_check < timedelta(seconds=30)):
        db.commit()
        return service.serialize(action)
    if action.status == "checking":
        
        
        action.status = "failed"
        action.result = {**action.result, "failure_reason": "precheck_timeout", "retry_allowed": True,
            "note": "提交前核查超时，本次未向领星发起创建；原记录已保留，可重新核对后提交。",
            "reconciled_at": at.isoformat(sep=" ")}
        action.updated_at = at
        db.commit()
        return service.serialize(action)
    token = str(uuid.uuid4())
    previous = action.status
    action.result = {**action.result, "reconcile_started_at": at.isoformat(sep=" "), "reconcile_token": token}
    db.commit()
    try:
        status, result = evidence(action)
    except HTTPException as error:
        status, result = "unknown", {"note": "提交超时，原结果核查未完成：" + str(error.detail)}
    except Exception:
        status, result = "unknown", {"note": "提交超时，领星核查暂不可用，请稍后核查原结果。"}
    service.guard(db)
    db.refresh(action)
    if action.status != previous or action.result.get("reconcile_token") != token:
        db.commit()
        return service.serialize(action)
    action.status = status
    action.result = {**action.result, **result, "reconciled_at": service.now().isoformat(sep=" ")}
    action.result.pop("reconcile_started_at", None)
    action.updated_at = service.now()
    db.commit()
    return service.serialize(action)


@router.post("/{action_id}/reconcile")
def reconcile_record(action_id: str, user: User = Depends(permission), db: Session = Depends(get_db)):
    return reconcile(service.authorized_action(db, action_id, user.id), user, db)


@router.post("/{action_id}/retry")
def retry_record(action_id: str, user: User = Depends(permission), db: Session = Depends(get_db)):
    action = service.authorized_action(db, action_id, user.id)
    authorize(action, user, db, write=True)
    service.guard(db)
    db.refresh(action)
    if action.result.get("retry_action_id"):
        child = service.authorized_action(db, action.result["retry_action_id"], user.id)
        db.commit()
        return service.serialize(child)
    if action.status != "failed" or not action.result.get("retry_allowed") or not action.payload.get("plan_batch"):
        raise HTTPException(409, "请先核查原提交结果，确认失败后才能按原记录重提")
    claimed = live.stamp(action.result.get("retry_claimed_at"))
    if claimed and service.now()-claimed < timedelta(minutes=2):
        raise HTTPException(409, "原记录正在准备重提，请稍后读取提交记录")
    token = str(uuid.uuid4())
    action.result = {**action.result, "retry_claimed_at": service.now().isoformat(sep=" "), "retry_token": token}
    db.commit()
    try:
        remark = action.payload["request"].get("remark", "")
        signature = service.portal_plan_remark("", user)
        if remark.endswith(signature):
            remark = remark[:-len(signature)]
        if action.payload.get("catalog_batch"):
            from . import catalog_purchase_check as checks
            from . import catalog_purchase_service as batch
            from .catalog_purchase_schemas import CatalogCheck, CatalogCheckTarget, CatalogPlanItem, CatalogPreview
            items = [CatalogPlanItem(**{**item, "exclude_action_id": None, "allow_existing": False}) for item in action.payload["catalog_items"]]
            targets = [CatalogCheckTarget(**item.model_dump(exclude={"quantity", "wid", "expect_date", "remark", "check_fingerprint", "allow_existing"})) for item in items]
            checked = checks.check(api(), CatalogCheck(targets=targets), user, db)["rows"]
            if any(row["status"] != "clear" for row in checked):
                raise HTTPException(409, "原商品当前已有采购或信息待核，本次未重提")
            body = CatalogPreview(items=[item.model_copy(update={"check_fingerprint": row["fingerprint"]}) for item, row in zip(items, checked)],
                remark=remark)
        else:
            from . import purchase_plan_batch as batch
            items = [api().PlanBatchItem(**{**item, "allow_existing": False}) for item in action.payload["items"]]
            with api()._get_engine().connect() as conn:
                targets = [api().PlanCheckTarget(**item.model_dump(exclude={"quantity", "wid", "expect_date", "remark", "check_fingerprint", "allow_existing"})) for item in items]
                selected = live.selected(conn, db, user, targets, api().resolve_plan, api().plan_shops,
                    api()._resolve_user_sid_filter(user, db, conn, None), service.now())
            checked = live.check(db, selected, api().post_lingxing, service.now())["rows"]
            if any(row["status"] != "clear" for row in checked):
                raise HTTPException(409, "原商品当前已有采购或信息待核，本次未重提")
            body = api().PlanBatchPreview(items=[item.model_copy(update={"check_fingerprint": row["fingerprint"]}) for item, row in zip(items, checked)],
                remark=remark)
        preview = batch.preview(api(), body, user, db)
        child = service.authorized_action(db, preview["id"], user.id)
        service.guard(db)
        db.refresh(action)
        if action.status != "failed" or action.result.get("retry_token") != token:
            raise HTTPException(409, "原重提记录发生变化，请刷新提交记录")
        action.result = {**action.result, "retry_action_id": child.id}
        child.result = {**child.result, "retry_of": action.id}
        db.commit()
        return batch.execute(api(), child, user, db)
    except Exception:
        db.rollback()
        service.guard(db)
        db.refresh(action)
        if action.result.get("retry_token") == token:
            result = dict(action.result)
            result.pop("retry_claimed_at", None)
            action.result = result
            db.commit()
        raise
