"""只读本地飞书异常镜像，按本次已完整签收的 PO＋SKU 标注库存结果。

不读取飞书、不修改库存数量，也不把子件不良数折成组合品套数。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import logging
from uuid import uuid4

from sqlalchemy import or_, select

import database
from config import config
from stock_check.exception_models import StockExceptionRecord, StockExceptionSyncState
from stock_check.exception_sources import EXCEPTION_SOURCES, SOURCE_BY_ID
from stock_check.timing import observe, operation_snapshot, request_timings

logger = logging.getLogger(__name__)
_BATCH_SIZE = 800
_DEFAULT_STALE_MINUTES = 15


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _sync_status(state, now):
    if state is None or (state.last_success_at is None and state.status == "new"):
        return {"status": "never", "synced_at": None, "revision": 0}
    if state.last_success_at is None:
        return {"status": "unavailable", "synced_at": None, "revision": state.revision or 0}
    options = (config.get("stock_check") or {}).get("exception_sheet") or {}
    minutes = options.get("stale_minutes", _DEFAULT_STALE_MINUTES)
    if type(minutes) is not int or minutes <= 0:
        minutes = _DEFAULT_STALE_MINUTES
    synced_at = _utc(state.last_success_at)
    stale = state.status != "ready" or _utc(now) - synced_at > timedelta(minutes=minutes)
    return {"status": "stale" if stale else "ready", "synced_at": synced_at.isoformat(),
            "revision": state.revision or 0}


def _record_payload(record):
    return {"source_id": record.source_id,
            "source_name": SOURCE_BY_ID[record.source_id].source_name,
            "source_row": record.source_row, "sku": record.sku or "",
            "combo_sku": record.combo_sku or "", "purchase_order": record.purchase_order or "",
            "bad_quantity": record.bad_quantity,
            "quantity_status": record.quantity_status,
            "quantity_scope": record.quantity_scope,
            "merged_bad_quantity": record.merged_bad_quantity,
            "quantity_range": record.quantity_range or "",
            "detail": record.detail or "", "handling_result": record.handling_result or "",
            "handling_date": record.handling_date or "", "replenishment": record.replenishment or "",
            "source_url": record.source_url or ""}


def _source_status(source, state, now):
    return dict(_sync_status(state, now), source_id=source.source_id, source_name=source.source_name)


def _unavailable_source(source):
    return {"source_id": source.source_id, "source_name": source.source_name,
            "status": "unavailable", "synced_at": None, "revision": 0}


def _combined_status(sources):
    successful = [source for source in sources if source["synced_at"] is not None]
    if all(source["status"] == "ready" for source in sources):
        status = "ready"
    elif successful:
        status = "stale"
    elif all(source["status"] == "never" for source in sources):
        status = "never"
    else:
        status = "unavailable"
    return {"status": status,
            "synced_at": min((source["synced_at"] for source in successful),
                             key=datetime.fromisoformat) if successful else None,
            "revision": sum(source["revision"] for source in sources), "sources": sources}


def _record_key(record):
    
    return record.get("source_id", 1), record["source_row"]


def _read_source_records(factory, source, sku_keys, parent_keys, now):
    """每个来源独立短连接；同步跨版本只放弃该来源，不混用快照。"""
    with factory() as db:
        state = db.get(StockExceptionSyncState, source.source_id)
        status = _source_status(source, state, now)
        if state is None or state.last_success_at is None:
            return status, []
        revision = state.revision
        records = {}
        for offset in range(0, max(len(sku_keys), len(parent_keys)), _BATCH_SIZE):
            clauses = []
            if sku_keys[offset:offset + _BATCH_SIZE]:
                clauses.append(StockExceptionRecord.sku.in_(sku_keys[offset:offset + _BATCH_SIZE]))
            if parent_keys[offset:offset + _BATCH_SIZE]:
                clauses.append(StockExceptionRecord.combo_sku.in_(parent_keys[offset:offset + _BATCH_SIZE]))
            statement = select(StockExceptionRecord).where(
                StockExceptionRecord.source_id == source.source_id, or_(*clauses))
            for record in db.scalars(statement):
                records[record.source_row] = _record_payload(record)
        current = db.get(StockExceptionSyncState, source.source_id, populate_existing=True)
        if current is None or current.revision != revision:
            raise RuntimeError("ExceptionMirrorChanged")
        return _source_status(source, current, now), sorted(records.values(), key=_record_key)


def _read_records(skus, parents, now):
    """慢库存查询结束后才读相关 SKU；两来源独立失败和版本核对。"""
    factory = database.SessionLocal
    if factory is None:
        raise RuntimeError("ExceptionMirrorUnavailable")
    sources, records = [], []
    sku_keys, parent_keys = sorted(skus), sorted(parents)
    for source in EXCEPTION_SOURCES:
        try:
            status, found = _read_source_records(factory, source, sku_keys, parent_keys, now)
        except Exception as error:
            logger.warning("event=stock_check.exceptions.source_unavailable source_id=%s error_type=%s",
                           source.source_id, type(error).__name__)
            status, found = _unavailable_source(source), []
        sources.append(status)
        records.extend(found)
    return _combined_status(sources), sorted(records, key=_record_key)


def _load_records(skus, parents, now):
    with observe("stock_exceptions", "database", requested_skus=len(skus), requested_parents=len(parents)) as counts:
        status, records = _read_records(skus, parents, now)
        counts["records"] = len(records)
        return status, records


def _signed_purchase_orders(row):
    """单张 PO 的所有包裹完整签收才沿用库存引擎的「已签收未入库」口径。"""
    groups = defaultdict(list)
    for shipment in (row.get("breakdown") or {}).get("shipments") or []:
        if isinstance(shipment, dict) and shipment.get("order_sn"):
            groups[str(shipment["order_sn"]).strip().upper()].append(shipment)
    signed = set()
    for purchase_order, shipments in groups.items():
        if not all(shipment.get("status") == "signed" for shipment in shipments):
            continue
        counts = [shipment.get("parcels") for shipment in shipments]
        quantities = [shipment.get("qty") for shipment in shipments]
        if not all(type(count) is int and count > 0 for count in counts):
            continue
        if not all(type(quantity) is int and quantity > 0 for quantity in quantities):
            continue
        numbers = {str(shipment.get("number") or "").strip() for shipment in shipments}
        if "" not in numbers and len(numbers) >= max(counts):
            signed.add(purchase_order)
    return signed


def _match_records(records, purchase_orders):
    matched = []
    for record in records:
        purchase_order = record["purchase_order"].strip().upper()
        if not purchase_order:
            matched.append(dict(record, kind="needs_review"))
        elif purchase_order in purchase_orders:
            matched.append(dict(record, kind="matched"))
    return matched


def _enrich_result(body, *, now=None):
    """Best effort 附加；取数失败明确标 unavailable，库存、填量和导出保持原值。"""
    now = now or datetime.now(timezone.utc)
    items = body.get("items") or []
    skus = {str(row.get("sku") or "").strip() for row in items}
    parents = {str(row.get("sku") or "").strip() for row in items if row.get("combo")}
    skus.update(str(part.get("sku") or "").strip() for row in items for part in row.get("parts") or [])
    skus.discard("")
    parents.discard("")
    try:
        status, records = _load_records(skus, parents, now)
    except Exception as error:
        
        logger.warning("event=stock_check.exceptions.unavailable error_type=%s", type(error).__name__)
        return dict(body, exception_sync=_combined_status(
            [_unavailable_source(source) for source in EXCEPTION_SOURCES]))
    by_sku, by_combo = defaultdict(list), defaultdict(list)
    for record in records:
        by_sku[record["sku"]].append(record)
        if record["sku"] and record["combo_sku"] and record["sku"] != record["combo_sku"]:
            by_combo[record["combo_sku"]].append(record)
    enriched = []
    for item in items:
        sku = str(item.get("sku") or "").strip()
        own_orders = _signed_purchase_orders(item)
        row = dict(item, exceptions=_match_records(by_sku[sku], own_orders))
        parts = []
        references = {}
        all_orders = set(own_orders)
        for part in item.get("parts") or []:
            part_sku = str(part.get("sku") or "").strip()
            part_orders = _signed_purchase_orders(part)
            all_orders.update(part_orders)
            found = _match_records(by_sku[part_sku], part_orders)
            parts.append(dict(part, exceptions=found))
            for record in found:
                references[_record_key(record)] = record
        
        for record in by_combo[sku] if item.get("combo") else []:
            if _record_key(record) in references:
                continue
            purchase_order = record["purchase_order"].strip().upper()
            if not purchase_order or purchase_order in all_orders:
                references[_record_key(record)] = dict(record, kind="needs_review")
        row["parts"] = parts
        row["parts_has_exceptions"] = bool(references)
        row["parts_exceptions"] = sorted(references.values(), key=_record_key)
        enriched.append(row)
    return dict(body, items=enriched, exception_sync=status)


def enrich_result(body, *, now=None):
    
    with request_timings(body.get("request_id") or uuid4().hex) as measurements:
        with observe("stock_exceptions", "enrich", requested_items=len(body.get("items") or [])):
            enriched = _enrich_result(body, now=now)
    performance = dict(body.get("performance") or {})
    performance.update(operation_snapshot(measurements))
    return dict(enriched, performance=performance)
