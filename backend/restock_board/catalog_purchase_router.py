"""Catalogue-only procurement view; retains the existing menu and database claim."""
from urllib.parse import urlsplit
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from portal.menu_access import require_any_menu
from . import catalog_purchase_check as checks
from . import catalog_purchase_source as source
from . import catalog_purchase_service as batch
from . import purchase_actions as service
from .catalog_purchase_schemas import CatalogCheck, CatalogOptions, CatalogOptionsBatch, CatalogPreview
from .purchase_warehouse_recommendation import recommend_warehouse

router = APIRouter(prefix="/catalog", tags=["新品首采"])
permission = require_any_menu("amz_restock_workbench", "amz")


def api():
    from . import purchase_action_router
    return purchase_action_router


def safe_image(value):
    if not isinstance(value, str) or any(ord(char) < 32 for char in value) or "\\" in value: return None
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme in {"https", "http"} and parsed.hostname and not parsed.username and not parsed.password else None
    except ValueError: return None


@router.get("/queue")
def queue(operator: str = Query(default="", max_length=100), search: str = Query(default="", max_length=26000),
          page: int = Query(default=1, ge=1, le=10000), page_size: int = Query(default=50, ge=1, le=100),
          user: User = Depends(permission), db: Session = Depends(get_db),
          first_purchase_status: Optional[Literal["first_pending", "planned", "ordered", "purchased", "unknown"]] = None,
          refresh: bool = False):
    live_checked_at = None
    if refresh:
        from .catalog_purchase_refresh import refresh as refresh_purchase_facts
        live_checked_at = refresh_purchase_facts(api(), db, user, operator.strip(), search, page, page_size, first_purchase_status)
    with api()._get_engine().connect() as conn:
        rows, total = source.queue_source(conn, db, user, operator.strip(), search, page, page_size, first_purchase_status)
        operators = source.operator_options(conn, db, user)
        allowed = api()._resolve_user_sid_filter(user, db, conn, None)
        visible_sids = {shop["sid"] for shop in source.shops(conn, allowed)}
        try:
            synced_at = checks.live.display_time(checks.watermark(conn, service.now(), max_age=None))
        except Exception:
            synced_at = None
        try:
            plans, orders = checks.read_facts(conn, rows) if rows else ([], [])
            history = {"status":"partial" if synced_at else "unavailable", "synced_at":synced_at,
                "note":"采购记录按已同步数据核对" if synced_at else "采购数据同步时间未取得，请稍后重试"}
            unknown_label = "未查到采购记录" if synced_at else "核对时间未取得"
        except Exception:
            if first_purchase_status or refresh:
                raise HTTPException(503, "首次采购状态暂不可读取，请稍后重试")
            plans, orders = [], []
            history = {"status":"unavailable", "synced_at":None,"note":"采购记录核对失败，请稍后重试"}
            unknown_label = "核对失败"
    items = []
    if live_checked_at:
        history["live_checked_at"] = live_checked_at
    for row in rows:
        state = checks.first_state(plans, orders, (row["product_id"], row["local_sku"]))
        if state == "pending_verification": state = "unknown"
        if first_purchase_status and state != first_purchase_status:
            raise HTTPException(503, "首次采购状态在读取期间变化，请重新查询")
        cancelled = state == "unknown" and any(checks.product_key(plan) == (row["product_id"], row["local_sku"]) and plan.get("status") in {-3, 124} for plan in plans)
        items.append({key:row[key] for key in ("source_kind","product_id","local_sku","product_name","operator","ownership_source","product_status","can_purchase","reason","has_offer")} | {
            "purchaser":row.get("purchaser"),
            "created_at":checks.live.display_time(checks.live.stamp(row.get("created_at"))),
            "image_url":safe_image(row["image_url"]),"first_purchase_status":state,"first_purchase_label":("采购计划已作废" if cancelled else unknown_label) if state == "unknown" else checks.LABELS[state],
            "hidden_history_exists":any(checks.product_key(plan)==(row["product_id"],row["local_sku"]) and plan.get("status") not in checks.CANCELLED and str(plan.get("sid") or "0") not in visible_sids for plan in plans)
                or any(checks.product_key(item)==(row["product_id"],row["local_sku"]) and order.get("status") not in checks.CANCELLED
                    and str(order.get("sub_status") or "0")!="7" and str(item.get("is_delete", "0"))=="0"
                    and str(item.get("sid") or "0") not in visible_sids for order in orders for item in order.get("item_list", []))})
    return {"items":items,"total":total,"page":page,"page_size":page_size,"operators":operators,"history":history}


@router.post("/options")
def options(body: CatalogOptions, user: User = Depends(permission), db: Session = Depends(get_db)):
    with api()._get_engine().connect() as conn:
        catalog = source.resolve(conn, db, user, body)
        allowed = api()._resolve_user_sid_filter(user, db, conn, None)
        shops = source.shops(conn, allowed, catalog["operator"])
        sid = body.plan_sid or None
        if sid: source.destination(conn, allowed, sid, catalog["operator"])
        warehouses = api().warehouses()
        return build_options(conn, db, user, body, catalog, allowed, shops, sid, warehouses)


def build_options(conn, db, user, body, catalog, allowed, shops, sid, warehouses):
    recommendation = recommend_warehouse(conn,{"sid":sid,"local_sku":catalog["local_sku"]},allowed,warehouses,at=service.now()) if sid else None
    actions, blocked = checks.pending(db,user,[catalog["local_sku"]])
    return {"identity":body.model_dump(exclude={"plan_sid"}),"product_name":catalog["product_name"],"operator":catalog["operator"],
        "purchaser":catalog.get("purchaser"),
        "shops":shops,"default_plan_sid":sid,"warehouses":warehouses,"default_wid":recommendation["recommended_wid"] if recommendation else None,
        "warehouse_recommendation":recommendation,"pending_actions":actions,"blocked_by_pending":blocked}


@router.post("/options-batch")
def options_batch(body: CatalogOptionsBatch, user: User = Depends(permission), db: Session = Depends(get_db)):
    with api()._get_engine().connect() as conn:
        catalogs = source.resolve_batch(conn, db, user, body.items)
        allowed = api()._resolve_user_sid_filter(user, db, conn, None)
        shops = source.shops(conn, allowed, catalogs[0]["operator"])
        destinations = [item.plan_sid or None for item in body.items]
        for sid in set(destinations) - {None}:
            source.destination(conn, allowed, sid, catalogs[0]["operator"])
        warehouses = api().warehouses()
        return {"items": [build_options(conn, db, user, item, catalog, allowed, shops, sid, warehouses)
            for item, catalog, sid in zip(body.items, catalogs, destinations)]}


@router.post("/check")
def check(body: CatalogCheck, user: User = Depends(permission), db: Session = Depends(get_db)):
    return checks.check(api(),body,user,db)


@router.post("/preview")
def preview(body: CatalogPreview, user: User = Depends(permission), db: Session = Depends(get_db)):
    return batch.preview(api(),body,user,db)


@router.get("/{action_id}")
def status(action_id: str, user: User = Depends(permission), db: Session = Depends(get_db)):
    action = service.authorized_action(db,action_id,user.id)
    batch.authorize(api(),action,user,db)
    return service.serialize(action)


@router.post("/{action_id}/execute")
def execute(action_id: str, user: User = Depends(permission), db: Session = Depends(get_db)):
    return batch.execute(api(),service.authorized_action(db,action_id,user.id),user,db)
