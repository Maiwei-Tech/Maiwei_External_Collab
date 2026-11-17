"""Restock workbench shipment drafts; no orders, stock locks or paid trace queries."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from io import BytesIO
import json
import logging
from time import monotonic
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from openpyxl import load_workbook

from auth.models import User
from database import get_db
from mwkj2_api.inventory_router import _get_engine, _resolve_sid_filter, _resolve_restock_operator_scope
from portal.menu_access import require_any_menu
from shipping_listing_lookup import lookup_listings
from .qc_status import qc_status
from .restock_schemas import RestockCandidateRequest, RestockPlanRequest
from .restock_service import load_restock_candidates, validate_targets
from .service import allocate, attach_product_types, load_channel_options, load_filter_options, pending_listing_skus, preview_summary
from product_lifecycle.services.logistics_modes import normalize as normalize_transport
from .signed_evidence import load_signed_orders
from .workbook import build_workbook, download_filename, text_cell
from .creation_records import attempt
from . import name_memory, customs_names

router = APIRouter(prefix="/api/restock-shipping", tags=["备货发货草稿"])
permission = require_any_menu("amz_restock_workbench", "amz")
log = logging.getLogger(__name__)


def timestamp():
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")


def scoped_options(conn, user, db):
    names = _resolve_restock_operator_scope(user, db)
    sids = _resolve_sid_filter(user, db, conn)
    return load_filter_options(conn, sids, names, include_department=True)


@router.get("/filters")
def filters(user: User = Depends(permission), db: Session = Depends(get_db)):
    try:
        with _get_engine().connect() as conn:
            options = scoped_options(conn, user, db)
            options["channels"] = load_channel_options(conn, [shop["name"] for shop in options["shops"]])
            return options
    except (SQLAlchemyError, RuntimeError, OSError):
        raise HTTPException(503, "运营、店铺或历史渠道暂不可用，请稍后重试")


def candidate_destinations(options, payload):
    destinations = {shop["sid"]: dict(shop) for shop in options["shops"]
                    if not payload.operator or shop["operator"] == payload.operator.strip()}
    if any(target.sid not in destinations for target in payload.targets):
        raise HTTPException(403, "目标店铺不在当前运营或店铺权限范围内")
    return destinations


def candidates(payload, user, db, *, include_names=True):
    targets = [target.model_dump() for target in payload.targets]
    selected_skus = {selection.sku.strip().casefold() for selection in getattr(payload, "selections", ()) if selection.sku}

    def read_items(conn, destinations, live_listings=None):
        signed_loader = lambda orders: load_signed_orders(conn, db, user.id, orders)
        live = {"live_listings": live_listings} if live_listings else {}
        items = load_restock_candidates(
            conn, destinations, targets, signed_loader, planning_mode=payload.planning_mode,
            prefill_suggestions=payload.prefill_suggestions, **live)
        if payload.planning_mode == "manual":
            from . import stock_transfer
            stock_transfer.attach(conn, destinations, items)
            from . import manual_stock
            manual_stock.attach(items)
        return attach_product_types(conn, items)

    try:
        engine = _get_engine()
        with engine.connect() as conn:
            options = scoped_options(conn, user, db)
            destinations = candidate_destinations(options, payload)
            validate_targets(destinations, targets)
            grouped = {}
            for target in targets:
                grouped.setdefault(target["sid"], {})[target["local_sku"]] = target
            pending = {sid: skus for sid, offers in grouped.items()
                       if (skus := pending_listing_skus(conn, destinations[sid], list(offers), offers))}
            if not pending:
                items = read_items(conn, destinations)
        if pending:
            
            deadline = monotonic() + 20
            live_listings = {}
            prioritized = sorted(
                ((sid, sku) for sid, skus in pending.items() for sku in skus),
                key=lambda pair: pair[1].casefold() not in selected_skus)
            by_store = {}
            for sid, sku in prioritized[:50]:
                by_store.setdefault(sid, []).append(sku)
            for sid, active in by_store.items():
                timeout = deadline - monotonic()
                if timeout > 0:
                    live_listings[sid] = lookup_listings(sid, active, timeout=timeout)
            for sid, skus in pending.items():
                results = live_listings.get(sid, {})
                live_listings[sid] = {
                    sku: results.get(sku, {"status": "not_checked", "candidates": []})
                    for sku in skus
                }
            with engine.connect() as conn:
                items = read_items(conn, destinations, live_listings)
        if payload.planning_mode == "manual":
            items = customs_names.attach(items, destinations) if include_names else customs_names.use_product_names(items)
        return name_memory.attach(db, user, items)
    except (SQLAlchemyError, RuntimeError, OSError):
        log.warning("restock shipping source unavailable", exc_info=False)
        raise HTTPException(503, "备货建议、库存或已有计划暂不可用，请稍后重试")


@router.post("/candidates")
def get_candidates(payload: RestockCandidateRequest, user: User = Depends(permission), db: Session = Depends(get_db),
                   defer_names: bool = False):
    return {"items": candidates(payload, user, db, include_names=not defer_names), "queried_at": timestamp(), "draft": True}


@router.post("/names")
def get_names(payload: RestockCandidateRequest, user: User = Depends(permission), db: Session = Depends(get_db)):
    if payload.planning_mode != "manual":
        raise HTTPException(422, "合并品名补全仅用于自主发货清单")
    try:
        with _get_engine().connect() as conn:
            destinations = candidate_destinations(scoped_options(conn, user, db), payload)
            items = customs_names.load_name_items(conn, destinations, payload.targets)
        
        db.rollback()
        items = customs_names.attach(items, destinations)
        return {"items": name_memory.attach(db, user, items)}
    except (SQLAlchemyError, RuntimeError, OSError):
        log.warning("restock shipping names unavailable", exc_info=False)
        raise HTTPException(503, "在线品名暂不可用，暂用产品名称，可稍后重试")


def prepare_tickets(payload, user, db, *, split_recheck=False, record=None):
    items = candidates(payload, user, db)
    from . import manual_stock
    manual_stock.apply(items, payload.selections, payload.planning_mode == "manual")
    from . import stock_transfer
    stock_transfer.apply(items, payload.selections, payload.planning_mode == "manual")
    if record is not None:
        record.capture_selection(items, payload)
    indexed = {item["key"]: item for item in items}
    allocations, reasons = {}, {}
    for choice in payload.selections:
        item = indexed.get(choice.key)
        if item is None:
            if choice.sku:
                issue = next((row["listing_issue"] for row in items if row.get("listing_issue")
                              and row["sku"].casefold() == choice.sku.strip().casefold()), "")
                if issue:
                    raise HTTPException(409, f"{choice.sku}：{issue}")
            raise HTTPException(409, "产品状态已变化，请刷新后重新确认")
        if choice.sku and choice.sku.strip().casefold() != item["sku"].casefold():
            raise HTTPException(409, "商品与所选计划不一致，请刷新后重新确认")
        if item.get("listing_issue"):
            raise HTTPException(409, f"{item['sku']}：{item['listing_issue']}")
        if payload.planning_mode == "suggestion" and (item.get("snapshot_id") != choice.snapshot_id
                or item.get("snapshot_generated_at") != choice.snapshot_generated_at
                or item.get("allocation_version") != choice.allocation_version):
            raise HTTPException(409, "建议快照已变化，请刷新后重新确认")
        transport = normalize_transport(choice.channel or payload.channel)
        if payload.planning_mode == "manual" and (transport["transport"] not in {"air", "land", "sea"}
                or transport["ambiguous"] or transport["suspended"]):
            raise HTTPException(422, "请选择空派、海派或卡航")
        mode = transport["transport"]
        mode = {"air": "air", "land": "kahang", "sea": "sea"}.get(mode)
        routes = allocations.setdefault(choice.key, dict(air=0, kahang=0, sea=0, total=0))
        if mode:
            routes[mode] += choice.quantity
        routes["total"] += choice.quantity
        if choice.deviation_reason.strip():
            reasons.setdefault(choice.key, set()).add(choice.deviation_reason.strip())
    for key, routes in allocations.items():
        item = indexed[key]
        
        
        if payload.planning_mode == "suggestion" and routes != item.get("executable_channels") and not reasons.get(key) and not split_recheck:
            raise HTTPException(422, "修改建议数量或发货方式时，请填写调整原因")
        item["deviation_reason"] = "；".join(sorted(reasons.get(key, set())))
    selected = {choice.key for choice in payload.selections}
    skus = sorted({item["sku"] for item in items if item["key"] in selected})
    with ThreadPoolExecutor(max_workers=3) as pool:
        evidence = dict(zip(skus, pool.map(qc_status, skus)))
    for item in items:
        if item["sku"] in evidence:
            item["qc_evidence"] = evidence[item["sku"]]
    return allocate(items, payload.selections, payload.channel, allow_channel_allocations=True, australia_rules=True,
                    allow_missing_packaging=payload.planning_mode == "manual",
                    summary_only=payload.planning_mode == "manual" and payload.layout_version == "operator-summary-v1")


@router.post("/preview")
def preview(payload: RestockPlanRequest, user: User = Depends(permission), db: Session = Depends(get_db)):
    with attempt(db, user, payload, "restock", "preview") as record:
        capture = {"record": record} if payload.record_key else {}
        tickets = record.tickets if record.replay else prepare_tickets(payload, user, db, **capture)
        if not record.replay:
            name_warning = name_memory.remember(
                db, user, [item for ticket in tickets for item in ticket["items"]], payload.selections)
            if record.batch is not None:
                record.batch.creation_record = {**record.batch.creation_record, "name_memory_warning": name_warning}
        else:
            name_warning = record.batch.creation_record.get("name_memory_warning", "")
        record.complete(tickets)
        return {"tickets": tickets, "summary": preview_summary(tickets),
                "can_export": all(ticket.get('dispatch_ready', True) for ticket in tickets),
                "queried_at": timestamp(), "draft": True, "name_memory_warning": name_warning, **record.response_fields()}


@router.post("/export")
def export(payload: RestockPlanRequest, user: User = Depends(permission), db: Session = Depends(get_db)):
    with attempt(db, user, payload, "restock", "export") as record:
        if record.replay:
            output, filename = record.file, record.filename
        else:
            capture = {"record": record} if payload.record_key else {}
            tickets = prepare_tickets(payload, user, db, **capture)
            record.capture(tickets)
            blocked = [ticket for ticket in tickets if not ticket.get('dispatch_ready', True)]
            if blocked:
                raise HTTPException(422, '本批有方案未达起送条件，暂不能下载：' + '；'.join(
                    f"{ticket['ticket']} · {ticket['dispatch_note']}" for ticket in blocked))
            output = render_workbook(tickets, payload)
            filename = download_filename(tickets, payload.channel, payload.plan_date).replace("新品到货发货计划", "备货发货草稿")
            record.complete(tickets, file=output, filename=filename)
        return Response(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}", "Cache-Control": "no-store",
                                 **record.headers()})


def render_workbook(tickets, payload):
    """The download and each approval attachment keep the same inventory audit sheet."""
    output = build_workbook(tickets, payload, timestamp())
    workbook = load_workbook(BytesIO(output))
    audit = workbook.create_sheet("库存依据" if payload.planning_mode == "manual" else "建议依据")
    audit.append(["店铺", "SKU", "ASIN", "Seller SKU", "仓库", "本次方式", "本次数量",
                  "建议来源", "快照ID", "生成时间", "分配版本", "原建议渠道", "当前可执行渠道",
                  "原可分配量", "分配来源", "调整原因", "计划方式", "FNSKU", "FNSKU来源"])
    for ticket in tickets:
        for item in ticket["items"]:
            allocation = item.get("dispatch_allocation") or {}
            audit.append([item["shop"], item["sku"], item["asin"], item["msku"], item["warehouse"],
                item["channel"], item["quantity"], item.get("snapshot_source"), item.get("snapshot_id"),
                item.get("snapshot_generated_at"), item.get("allocation_version"),
                json.dumps(item.get("suggested_channels"), ensure_ascii=False),
                json.dumps(item.get("executable_channels"), ensure_ascii=False), allocation.get("readyQty"),
                json.dumps(allocation.get("sources"), ensure_ascii=False), item.get("deviation_reason"),
                "自主发货" if payload.planning_mode == "manual" else "按建议发货",
                item["fnsku"], {"manual": "本次计划人工填写", "live": "领星实时回查"}.get(
                    item.get("fnsku_source"), "领星链接")])
    audit.freeze_panes = "A2"
    audit.auto_filter.ref = audit.dimensions
    for row in audit.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str):
                text_cell(cell, cell.value)
    audited_output = BytesIO()
    workbook.save(audited_output)
    return audited_output.getvalue()
