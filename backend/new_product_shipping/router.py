from datetime import datetime
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_any_menu
from mwkj2_api.inventory_router import _get_engine, _resolve_sid_filter, _resolve_restock_operator_scope
from shipping_listing_lookup import MAX_SKUS as MAX_LISTING_SKUS, lookup_listings
from .schemas import CandidateRequest, PlanRequest
from .automatic_channels import MODES
from .signed_evidence import load_signed_orders
from .qc_status import qc_status
from .sales_context import attach_sales_context
from .profit_context import load_profit_offers, read_profit_context
from .service import allocate, channel_price_refs, load_available_candidates, load_candidates, load_channel_options, load_filter_options, load_manual_candidates, load_signed_candidates, resolve_destination
from .service import attach_product_types, load_pending_signature_page, pending_purchase_rows, preview_summary, quantity
from .service import find_available_candidates, find_signed_candidates, pending_listing_skus
from .workbook import build_check_workbook, build_workbook, download_filename
from .creation_records import attempt

router = APIRouter(prefix="/api/new-product-shipping", tags=["新品发货计划"],
                   dependencies=[Depends(require_any_menu("amz", "amz_merchandising"))])
log = logging.getLogger(__name__)


def candidates(user, db, operator, shop_sid="", skus=None, source="new", *, listing_skus=None):
    names = _resolve_restock_operator_scope(user, db)
    if operator and names is not None and operator not in names:
        raise HTTPException(403, "无权查看该运营的发货产品")

    def scope(conn):
        sids = _resolve_sid_filter(user, db, conn)
        if shop_sid and sids is not None and shop_sid not in sids:
            raise HTTPException(403, "无权查看该店铺的发货产品")
        options = load_filter_options(conn, sids, names)
        destination = resolve_destination(options, operator, shop_sid, required=bool(skus) or source in {"signed", "available"})
        return sids, options, destination

    def read(conn, authorized, signed_loader, *, found=None, items=None, live=None):
        sids, options, destination = authorized
        live_args = {"live_listings": live} if live is not None else {}
        if skus:
            items = load_manual_candidates(conn, destination, skus, signed_loader=signed_loader, **live_args)
        elif source == "available":
            items = load_available_candidates(conn, destination, signed_loader, found=found, **live_args)
        elif source == "signed":
            items = load_signed_candidates(conn, destination, signed_loader, found=found, **live_args)
        else:
            if items is None:
                items = load_candidates(conn, sids, operator, names, destination["sid"] if destination else "",
                                        signed_loader=signed_loader, **live_args)
            owners = {shop["sid"]: shop["operator"] for shop in options["shops"]}
            for item in items:
                item["operator"] = owners.get(item["sid"], "")
        return attach_sales_context(conn, attach_product_types(conn, items))

    try:
        with _get_engine().connect() as conn:
            authorized = scope(conn)
            sids, _, destination = authorized
            signed_loader = lambda orders: load_signed_orders(conn, db, user.id, orders)
            if not destination:
                return read(conn, authorized, signed_loader)
            found = items = None
            if skus:
                eligible = skus
            elif source == "available":
                found = find_available_candidates(conn, destination, signed_loader)
                eligible = found[0]
            elif source == "signed":
                found = find_signed_candidates(conn, destination, signed_loader)
                eligible = found[0]
            else:
                items = load_candidates(conn, sids, operator, names, destination["sid"],
                                        signed_loader=signed_loader)
                eligible = [item["sku"] for item in items if item["sid"] == destination["sid"]]
            if listing_skus:
                eligible = [sku for sku in eligible if sku.casefold() in listing_skus]
            pending = pending_listing_skus(conn, destination, eligible) if eligible else []
            if not pending:
                return read(conn, authorized, signed_loader, found=found, items=items)

        
        
        pending_by_sku = {}
        for sku in pending:
            pending_by_sku.setdefault(sku.casefold(), sku)
        pending = list(pending_by_sku.values())
        live = {sku.casefold(): {"status": "not_checked", "candidates": []} for sku in pending[MAX_LISTING_SKUS:]}
        live.update({sku.casefold(): result for sku, result in
                     lookup_listings(destination["sid"], pending[:MAX_LISTING_SKUS]).items()})
        with _get_engine().connect() as conn:
            authorized = scope(conn)
            if authorized[2] != destination:
                raise HTTPException(409, "店铺或出货仓配置已变化，请重新查询发货产品")
            return read(conn, authorized, lambda orders: load_signed_orders(conn, db, user.id, orders),
                        found=found, live=live)
    except SQLAlchemyError:
        log.warning("new product shipping source unavailable", exc_info=False)
        raise HTTPException(503, "采购、库存、链接或发货计划数据源暂不可用，请稍后重试")


def timestamp():
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")


class TraceScope(CandidateRequest):
    shop_sid: str = Field(min_length=1, max_length=80)


class ProfitRequest(TraceScope):
    skus: list[str] = Field(min_length=1, max_length=20)


@router.post("/order-profit")
def get_order_profit(payload: ProfitRequest, user: User = Depends(get_current_active_user),
                     db: Session = Depends(get_db)):
    if not payload.skus:
        raise HTTPException(422, "请提供需要核对利润的SKU")
    names = _resolve_restock_operator_scope(user, db)
    if payload.operator and names is not None and payload.operator not in names:
        raise HTTPException(403, "无权查看该运营的发货产品")
    try:
        with _get_engine().connect() as conn:
            sids = _resolve_sid_filter(user, db, conn)
            if sids is not None and payload.shop_sid not in sids:
                raise HTTPException(403, "无权查看该店铺的发货产品")
            destination = resolve_destination(load_filter_options(conn, sids, names),
                                              payload.operator, payload.shop_sid, required=True)
            offers = load_profit_offers(conn, destination["sid"], payload.skus)
    except SQLAlchemyError:
        raise HTTPException(503, "店铺或链接数据暂不可用，利润待核对")
    return {"items": read_profit_context(offers), "queried_at": timestamp()}


class TraceOrdersRequest(TraceScope):
    offset: int = Field(default=0, ge=0, le=5000)


class TracePreviewRequest(TraceScope):
    order_sns: list[str] = Field(min_length=1, max_length=20)


class TraceBatchPreviewRequest(TraceScope):
    order_sns: list[str] = Field(min_length=1, max_length=200)


def pending_trace_source(conn, db, user, operator, shop_sid, skus=None):
    names = _resolve_restock_operator_scope(user, db)
    if operator and names is not None and operator not in names:
        raise HTTPException(403, "无权查看该运营的采购产品")
    sids = _resolve_sid_filter(user, db, conn)
    if sids is not None and shop_sid not in sids:
        raise HTTPException(403, "无权查看该店铺的采购产品")
    options = load_filter_options(conn, sids, names)
    destination = resolve_destination(options, operator, shop_sid, required=True)
    pending = pending_purchase_rows(conn, destination, skus=skus, include_operator_public=True)
    orders = sorted({row["order_sn"] for row in pending}, reverse=True)
    if not orders:
        return destination, []
    query = text("""SELECT order_sn, logistics_company, logistics_order_no
                    FROM erp_purchase_order_logistics
                    WHERE order_sn IN :orders AND is_deleted = 0
                      AND logistics_order_no IS NOT NULL AND logistics_order_no <> ''""").bindparams(
                          bindparam("orders", expanding=True))
    grouped = {sn: [] for sn in orders}
    products = {sn: {} for sn in orders}
    product_skus = sorted({row["sku"] for row in pending if row["sku"]})
    product_query = text("""SELECT sku, MAX(NULLIF(TRIM(product_name), '')) AS product_name
                            FROM productlist WHERE sku IN :skus GROUP BY sku
                            HAVING COUNT(DISTINCT NULLIF(TRIM(product_name), '')) = 1""").bindparams(
                                bindparam("skus", expanding=True))
    product_names = {}
    for start in range(0, len(product_skus), 500):
        for row in conn.execute(product_query, {"skus": product_skus[start:start + 500]}).mappings():
            product_names[str(row["sku"]).strip().upper()] = row["product_name"]
    for row in pending:
        sn, sku = row["order_sn"], row["sku"]
        if not sku:
            continue
        products[sn][sku] = products[sn].get(sku, 0) + max(0,
            quantity(row["quantity_real"]) - quantity(row["quantity_entry"]) - quantity(row["quantity_return"]))
    for start in range(0, len(orders), 500):
        for row in conn.execute(query, {"orders": orders[start:start + 500]}).mappings():
            grouped[row["order_sn"]].append({"company": row["logistics_company"] or "",
                                             "tracking": row["logistics_order_no"]})
    return destination, [{"order_sn": sn, "logistics": grouped[sn],
                          "products": [{"sku": sku, "product_name": product_names.get(str(sku).strip().upper(), ""),
                                        "pending": count} for sku, count in sorted(products[sn].items())]}
                         for sn in orders]


@router.post("/signed-trace/orders")
def signed_trace_orders(payload: TraceOrdersRequest, user: User = Depends(get_current_active_user),
                        db: Session = Depends(get_db)):
    with _get_engine().connect() as conn:
        destination, orders = pending_trace_source(conn, db, user, payload.operator, payload.shop_sid, payload.skus)
        signed = load_signed_orders(conn, db, user.id, [order['order_sn'] for order in orders[payload.offset:payload.offset+200]])
        for order in orders:
            order['already_signed'] = order['order_sn'] in signed
    end = payload.offset + 200
    return {"shop": destination["name"], "orders": orders[payload.offset:end],
            "total": len(orders), "truncated": end < len(orders),
            "next_offset": end if end < len(orders) else None}


@router.post('/signed-trace/batches/preview')
def signed_trace_batch_preview(payload: TraceBatchPreviewRequest, user: User = Depends(get_current_active_user),
                               db: Session = Depends(get_db)):
    from restock_board import purchase_actions as trace_service
    with _get_engine().connect() as conn:
        destination, orders = pending_trace_source(conn, db, user, payload.operator, payload.shop_sid, payload.skus)
    indexed = {order['order_sn']: order for order in orders}
    selected = list(dict.fromkeys(payload.order_sns))
    if not set(selected) <= indexed.keys():
        raise HTTPException(403, '采购单范围已变化，请重新查采购补量')
    batches, batch, tracks = [], [], set()
    for sn in selected:
        own = {(log['company'].strip(), log['tracking'].strip().upper()) for log in indexed[sn]['logistics']}
        if len(own) > 20:
            raise HTTPException(422, f'{sn} 单张采购单超过20个运单，请单独核查')
        if batch and (len(batch) == 20 or len(tracks | own) > 20):
            batches.append(batch)
            batch, tracks = [], set()
        batch.append(sn)
        tracks |= own
    if batch:
        batches.append(batch)
    previews = [trace_service.trace_preview(db, {'orders': orders}, batch) for batch in batches]
    identity = {'sid': destination['sid'], 'operator': destination['operator']}
    actions = []
    for batch, preview in zip(batches, previews):
        preview['order_sns'], preview['skus'] = batch, list(payload.skus)
        actions.append(trace_service.serialize(trace_service.prepare(db, user.id, identity, 'trace', preview)))
    return {'actions': actions, 'query_count': sum(preview['query_count'] for preview in previews)}


@router.post("/signed-trace/preview")
def signed_trace_preview(payload: TracePreviewRequest, user: User = Depends(get_current_active_user),
                         db: Session = Depends(get_db)):
    from restock_board import purchase_actions as trace_service

    with _get_engine().connect() as conn:
        destination, orders = pending_trace_source(conn, db, user, payload.operator, payload.shop_sid, payload.skus)
    preview = trace_service.trace_preview(db, {"orders": orders}, payload.order_sns)
    preview["order_sns"] = sorted(set(payload.order_sns))
    preview["skus"] = list(payload.skus)
    identity = {"sid": destination["sid"], "operator": destination["operator"]}
    return trace_service.serialize(trace_service.prepare(db, user.id, identity, "trace", preview))


@router.post("/signed-trace/{action_id}/execute")
def signed_trace_execute(action_id: str, index: int = Query(ge=0, le=19),
                         user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    from restock_board import purchase_actions as trace_service

    action = trace_service.authorized_action(db, action_id, user.id)
    if action.kind != "trace" or set(action.identity) != {"sid", "operator"}:
        raise HTTPException(403, "不是本页的物流查询")
    with _get_engine().connect() as conn:
        destination, orders = pending_trace_source(conn, db, user, action.identity["operator"], action.identity["sid"],
                                                  action.payload.get("skus", []))
    if destination["sid"] != action.identity["sid"] or destination["operator"] != action.identity["operator"]:
        raise HTTPException(409, "店铺运营已变化，请重新预览")
    preview = trace_service.trace_preview(db, {"orders": orders}, action.payload["order_sns"])
    return trace_service.execute_trace(db, action, index, preview)


@router.get("/candidates")
def get_candidates(operator: str = Query(default="", max_length=120),
                   shop_sid: str = Query(default="", max_length=80),
                   source: str = Query(default="new", pattern="^(new|signed|available)$"),
                   user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    return {"items": candidates(user, db, operator, shop_sid, source=source), "queried_at": timestamp(), "draft": True}


@router.get("/filters")
def get_filters(user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    names = _resolve_restock_operator_scope(user, db)
    try:
        with _get_engine().connect() as conn:
            options = load_filter_options(conn, _resolve_sid_filter(user, db, conn), names)
            options["channels"] = load_channel_options(conn, [shop["name"] for shop in options["shops"]])
    except SQLAlchemyError:
        raise HTTPException(503, "运营和店铺筛选数据暂不可用，请稍后重试")
    try:
        from product_lifecycle.router import _data as logistics_data
        _, profiles = logistics_data()
        options["channel_prices"] = channel_price_refs(profiles, options["shops"])
    except Exception:
        log.warning("shipment historical channel prices unavailable", exc_info=True)
        options["channel_prices"] = []
        options["channel_prices_unavailable"] = True
    options["actor_id"], options["viewer_id"] = str(user.id), user.id
    return options


@router.get("/pending-signatures")
def get_pending_signatures(operator: str = Query(default="", max_length=120),
                           shop_sid: str = Query(default="", max_length=80),
                           offset: int = Query(default=0, ge=0, le=1000000),
                           limit: int = Query(default=20, ge=1, le=100),
                           user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    names = _resolve_restock_operator_scope(user, db)
    if operator and names is not None and operator not in names:
        raise HTTPException(403, "无权查看该运营的采购产品")
    try:
        with _get_engine().connect() as conn:
            sids = _resolve_sid_filter(user, db, conn)
            if shop_sid and sids is not None and shop_sid not in sids:
                raise HTTPException(403, "无权查看该店铺的采购产品")
            destination = resolve_destination(load_filter_options(conn, sids, names), operator, shop_sid, required=True)
            page = load_pending_signature_page(conn, destination,
                lambda orders: load_signed_orders(conn, db, user.id, orders), offset, limit)
    except SQLAlchemyError:
        raise HTTPException(503, "待核采购或物流证据暂不可用，请稍后重试")
    return {**page, "shop": destination["name"], "operator": destination["operator"], "queried_at": timestamp()}


@router.get("/qc-status/{sku}")
def get_qc_status(sku: str, user: User = Depends(get_current_active_user)):
    if not sku or len(sku) > 100 or any(char in sku for char in "/\\\x00"):
        raise HTTPException(422, "SKU无效")
    return qc_status(sku)


@router.post("/lookup")
def lookup(payload: CandidateRequest, user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    if not payload.skus:
        raise HTTPException(422, "请粘贴要凑货的SKU")
    return {"items": candidates(user, db, payload.operator, payload.shop_sid, payload.skus),
            "requested_count": len(payload.skus), "queried_at": timestamp(), "draft": True}


@router.post("/preview")
def preview(payload: PlanRequest, user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    with attempt(db, user, payload, "direct", "preview") as record:
        capture = {"record": record} if payload.record_key else {}
        tickets = record.tickets if record.replay else (
            prepare_tickets(payload, user, db, preview_only=True, **capture) if payload.preview_only else prepare_tickets(payload, user, db, **capture))
        summary = preview_summary(tickets)
        record.complete(tickets)
        return {"tickets": tickets, "preview_only": payload.preview_only, "can_export": all(ticket.get('dispatch_ready', True) for ticket in tickets), "summary": summary, "queried_at": timestamp(), "draft": True, **record.response_fields()}


@router.post("/export-check")
def export_check(payload: CandidateRequest, user: User = Depends(get_current_active_user),
                 db: Session = Depends(get_db)):
    items = candidates(user, db, payload.operator, payload.shop_sid, payload.skus, payload.source)
    queried_at = timestamp()
    output = build_check_workbook(items, queried_at)
    filename = quote(f"发货库存核对表-{queried_at[:10]}.xlsx")
    return Response(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
                             "Cache-Control": "no-store"})


def prepare_tickets(payload, user, db, *, preview_only=False, record=None):
    hinted = {choice.sku.strip().casefold() for choice in payload.selections if choice.sku and choice.sku.strip()}
    lookup_scope = {"listing_skus": hinted} if hinted else {}
    items = candidates(user, db, payload.operator, payload.shop_sid, payload.skus, payload.source, **lookup_scope)
    if record is not None:
        record.capture_selection(items, payload)
    selected = {choice.key for choice in payload.selections}
    if hinted and selected - {item["key"] for item in items}:
        listing_issues = {item["sku"]: item.get("listing_issue") or item.get("issue_detail") for item in items
                          if item["sku"].casefold() in hinted and (item.get("listing_issue") or item.get("issue_detail"))}
        if listing_issues:
            raise HTTPException(409, "；".join(f"{sku}：{reason}" for sku, reason in sorted(listing_issues.items())))
    skus = sorted({item["sku"] for item in items if item["key"] in selected})
    with ThreadPoolExecutor(max_workers=3) as pool:
        evidence = dict(zip(skus, pool.map(qc_status, skus)))
    for item in items:
        if item["sku"] in evidence:
            item["qc_evidence"] = evidence[item["sku"]]
    tickets = allocate(items, payload.selections, payload.channel, allow_channel_allocations=True, australia_rules=True, preview_only=preview_only)
    for ticket in tickets:
        for item in ticket["items"]:
            item["transport_mode"] = item["channel"] if item["channel"] in MODES else ""
            item["channel_source"] = "物流专员安排具体线路" if item["channel"] in MODES else "原填写线路"
    return tickets


@router.post("/export")
def export(payload: PlanRequest, user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    with attempt(db, user, payload, "direct", "export") as record:
        if record.replay:
            output, filename = record.file, record.filename
        else:
            capture = {"record": record} if payload.record_key else {}
            tickets = prepare_tickets(payload, user, db, preview_only=True, **capture) if payload.preview_only else prepare_tickets(payload, user, db, **capture)
            record.capture(tickets)
            blocked = [ticket for ticket in tickets if not ticket.get('dispatch_ready', True)]
            if blocked:
                raise HTTPException(422, '本批有方案未达起送条件，暂不能下载：' + '；'.join(
                    f"{ticket['ticket']} · {ticket['dispatch_note']}" for ticket in blocked))
            output = build_workbook(tickets, payload, timestamp())
            filename = download_filename(tickets, payload.channel, payload.plan_date, preview_only=payload.preview_only)
            record.complete(tickets, file=output, filename=filename)
        return Response(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition":f"attachment; filename*=UTF-8''{quote(filename)}", "Cache-Control":"no-store",
                                 **record.headers()})


from .tracking_router import router as tracking_router

router.include_router(tracking_router)
